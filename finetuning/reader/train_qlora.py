"""QLoRA-train the question reader inside a SageMaker training job (one ml.g5.xlarge, spot).

Runs in the AWS PyTorch training container; ``requirements_qlora.txt`` is installed first by the
container (it is shipped as ``requirements.txt`` in the source bundle that ``sm_job`` builds).

    channels:  train/ (train.jsonl, manifest.json)   val/ (val.jsonl)
    output:    $SM_MODEL_DIR/adapter/ (LoRA adapter + tokenizer) and training_meta.json

What it does, in order:
- re-checks the train file's SHA-256 against the manifest that ``sm_job`` wrote (no silent swap);
- encodes each chat with the model's own template, checks the prompt (system + user, with the
  generation prompt) is a text prefix of the full chat, and tokenises prompt and answer apart;
- loads the base in 4-bit NF4 (double quant, bf16 compute), LoRA r=16 on every attention and
  MLP projection, loss on the assistant tokens only;
- trains in padded mini-batches (the examples are short), reports validation loss per epoch;
- saves the adapter after every epoch to the checkpoint folder, so a spot interruption resumes
  from the last finished epoch instead of from zero.

Pattern taken from yantra ``research_bench/ledger_ft/train_qlora.py`` (prefix-checked template,
assistant-only loss, NF4 config, training_meta.json).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def encode(tok, rec: dict, max_len: int) -> dict | None:
    """Token ids and labels (-100 on the prompt). ``None`` if longer than ``max_len``."""
    msgs = rec["messages"]
    if msgs[-1]["role"] != "assistant":
        raise ValueError("last message must be the assistant's answer")
    prompt = tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True)
    full = tok.apply_chat_template(msgs, tokenize=False)
    if not full.startswith(prompt):
        raise ValueError("chat template: the full conversation does not start with the prompt")
    # prompt and answer are tokenised apart, so a token can never straddle the boundary and the
    # model trains on exactly the prompt ids it will see at serving time
    p_ids = tok(prompt, add_special_tokens=False)["input_ids"]
    a_ids = tok(full[len(prompt):], add_special_tokens=False)["input_ids"]
    f_ids = p_ids + a_ids
    if not a_ids:
        raise ValueError("empty answer after the prompt")
    if len(f_ids) > max_len:
        return None
    return {"input_ids": f_ids, "labels": [-100] * len(p_ids) + f_ids[len(p_ids):]}


def batches(items: list[dict], size: int, pad_id: int, rng: random.Random | None):
    """Padded batches (right padding). Shuffled when ``rng`` is given."""
    order = list(range(len(items)))
    if rng is not None:
        rng.shuffle(order)
    for i in range(0, len(order), size):
        chunk = [items[j] for j in order[i:i + size]]
        width = max(len(e["input_ids"]) for e in chunk)
        ids = [e["input_ids"] + [pad_id] * (width - len(e["input_ids"])) for e in chunk]
        lab = [e["labels"] + [-100] * (width - len(e["labels"])) for e in chunk]
        att = [[1] * len(e["input_ids"]) + [0] * (width - len(e["input_ids"])) for e in chunk]
        yield ids, lab, att


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """The job's hyperparameters (SageMaker passes them as these flags) and its folders."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="Qwen/Qwen3-4B-Instruct-2507")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--r", type=int, default=16)
    ap.add_argument("--alpha", type=int, default=32)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--max-len", type=int, default=1024)
    ap.add_argument("--grad-ckpt", type=int, default=1,
                    help="1 = non-reentrant gradient checkpointing (batch 16 without it ran out of the "
                         "A10G's 24 GB on 10 Dec 2026); 0 = off")
    ap.add_argument("--val-max", type=int, default=400, help="validation rows used for the loss")
    ap.add_argument("--train-dir", default=os.environ.get("SM_CHANNEL_TRAIN", "train"))
    ap.add_argument("--val-dir", default=os.environ.get("SM_CHANNEL_VAL", "val"))
    ap.add_argument("--model-dir", default=os.environ.get("SM_MODEL_DIR", "out"))
    ap.add_argument("--ckpt-dir", default="/opt/ml/checkpoints")
    return ap.parse_args(argv)


def checked_manifest(train_dir: Path) -> dict:
    """The manifest ``sm_job`` wrote, after checking train.jsonl still has its SHA-256."""
    manifest = json.loads((train_dir / "manifest.json").read_text(encoding="utf-8"))
    got = sha256(train_dir / "train.jsonl")
    if got != manifest["sha256"]:
        raise SystemExit(f"train.jsonl sha256 {got} does not match the manifest {manifest['sha256']}")
    return manifest


@dataclass
class Encoded:
    """The encoded train and validation examples, how many were too long, the train lengths."""

    train: list[dict]
    val: list[dict]
    too_long: int
    lens: list[int]


def encode_all(tok, recs: list[dict], val_recs: list[dict], max_len: int) -> Encoded:
    """Encode both sets, dropping examples over ``max_len``; print the counts."""
    enc = [encode(tok, r, max_len) for r in recs]
    too_long = sum(e is None for e in enc)
    train = [e for e in enc if e is not None]
    val = [e for e in (encode(tok, r, max_len) for r in val_recs) if e is not None]
    lens = sorted(len(e["input_ids"]) for e in train)
    print(f"train {len(train)} (too long {too_long}), val {len(val)}; tokens median "
          f"{lens[len(lens) // 2]}, max {lens[-1]}", flush=True)
    return Encoded(train=train, val=val, too_long=too_long, lens=lens)


def load_model(a: argparse.Namespace):
    """The base in 4-bit NF4 with LoRA on every attention and MLP projection."""
    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, BitsAndBytesConfig

    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                             bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16)
    model = AutoModelForCausalLM.from_pretrained(a.base, quantization_config=bnb,
                                                 device_map="cuda", dtype=torch.bfloat16)
    # Non-reentrant checkpointing: the reentrant kind broke backward on 10 Dec 2026 ("element 0 of
    # tensors does not require grad"), and without checkpointing batch 16 ran out of GPU memory.
    model = prepare_model_for_kbit_training(
        model, use_gradient_checkpointing=bool(a.grad_ckpt),
        gradient_checkpointing_kwargs={"use_reentrant": False} if a.grad_ckpt else None)
    model = get_peft_model(model, LoraConfig(r=a.r, lora_alpha=a.alpha, lora_dropout=0.05,
                                             target_modules=TARGETS, task_type="CAUSAL_LM"))
    if a.grad_ckpt:
        model.enable_input_require_grads()
    return model


@dataclass
class Training:
    """The model, its optimiser and schedule, the data, and what the run has recorded so far."""

    model: Any
    opt: Any
    sched: Any
    params: list
    data: Encoded
    batch: int
    pad_id: int
    per_epoch: int
    steps_total: int
    trainable: int
    total: int
    curve: list = field(default_factory=list)
    vals: list = field(default_factory=list)
    step: int = 0


def make_training(model, data: Encoded, a: argparse.Namespace, pad_id: int) -> Training:
    """AdamW on the LoRA weights, a linear warm-up over 5% of the steps, then a cosine decay."""
    import torch

    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.0)
    per_epoch = math.ceil(len(data.train) / a.batch)
    steps_total = per_epoch * a.epochs
    warm = max(1, int(0.05 * steps_total))
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: (s + 1) / warm if s < warm else
        0.5 * (1 + math.cos(math.pi * (s - warm) / max(1, steps_total - warm))))
    return Training(model=model, opt=opt, sched=sched, params=params, data=data, batch=a.batch,
                    pad_id=pad_id, per_epoch=per_epoch, steps_total=steps_total,
                    trainable=trainable, total=total)


def loss_of(model, ids, lab, att):
    """The model's loss on one padded batch, in bf16 autocast."""
    import torch

    ids_t = torch.tensor(ids, device="cuda")
    lab_t = torch.tensor(lab, device="cuda")
    att_t = torch.tensor(att, device="cuda")
    with torch.autocast("cuda", dtype=torch.bfloat16):
        return model(input_ids=ids_t, attention_mask=att_t, labels=lab_t).loss


def val_loss(t: Training) -> float | None:
    """The mean validation loss per example, or None with no validation rows."""
    import torch

    if not t.data.val:
        return None
    t.model.eval()
    tot, n = 0.0, 0
    with torch.no_grad():
        for ids, lab, att in batches(t.data.val, t.batch, t.pad_id, None):
            tot += float(loss_of(t.model, ids, lab, att)) * len(ids)
            n += len(ids)
    t.model.train()
    return round(tot / n, 4)


def resume(t: Training, ckpt: Path) -> int:
    """After a spot interruption, load the adapter of the last finished epoch; returns the first
    epoch to run. On a fresh start, records the validation loss before training."""
    from peft import set_peft_model_state_dict

    state_file = ckpt / "state.json"
    if not state_file.exists():
        t.vals = [{"epoch": 0, "val_loss": val_loss(t)}]
        return 1
    st = json.loads(state_file.read_text(encoding="utf-8"))
    from safetensors.torch import load_file
    set_peft_model_state_dict(t.model, load_file(str(ckpt / "adapter" / "adapter_model.safetensors")))
    start_ep, t.curve, t.vals = st["epoch"] + 1, st["curve"], st["vals"]
    for _ in range((start_ep - 1) * t.per_epoch):
        t.sched.step()
    print(f"resumed after epoch {st['epoch']} from the checkpoint", flush=True)
    return start_ep


def train_epoch(t: Training, ep: int, t0: float) -> None:
    """One pass over the shuffled train set; the loss every 10 steps."""
    import torch

    ep_rng = random.Random(ep)
    for ids, lab, att in batches(t.data.train, t.batch, t.pad_id, ep_rng):
        loss = loss_of(t.model, ids, lab, att)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(t.params, 1.0)
        t.opt.step()
        t.sched.step()
        t.opt.zero_grad(set_to_none=True)
        t.step += 1
        t.curve.append({"step": t.step, "loss": round(float(loss), 4)})
        if t.step % 10 == 0 or t.step == t.steps_total:
            print(f"  epoch {ep} step {t.step}/{t.steps_total} loss {float(loss):.4f} "
                  f"{time.perf_counter() - t0:.0f}s peak "
                  f"{torch.cuda.max_memory_allocated() / 2**30:.2f} GiB", flush=True)


def training_meta(a: argparse.Namespace, manifest: dict, t: Training, secs: float) -> dict:
    """``training_meta.json``: the data, the settings, the losses and the hardware of this run."""
    import peft
    import torch
    import transformers

    data = t.data
    return {
        "base": a.base, "tag": a.tag, "dataset_sha256": manifest["sha256"],
        "dataset_rows": manifest.get("rows"), "subset": manifest.get("subset"),
        "train_examples": len(data.train), "val_examples": len(data.val),
        "too_long_skipped": data.too_long,
        "epochs": a.epochs, "steps": t.step, "batch": a.batch, "lr": a.lr, "lora_r": a.r,
        "lora_alpha": a.alpha, "lora_dropout": 0.05, "target_modules": TARGETS,
        "quant": "4-bit NF4, double quant, bf16 compute", "trainable_params": t.trainable,
        "total_params": t.total, "max_len": a.max_len,
        "token_lengths": {"median": data.lens[len(data.lens) // 2], "max": data.lens[-1]},
        "seconds": round(secs, 1),
        "peak_vram_allocated_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        "gpu": torch.cuda.get_device_name(0), "loss_curve": t.curve, "val_loss": t.vals,
        "versions": {"torch": torch.__version__, "transformers": transformers.__version__,
                     "peft": peft.__version__},
    }


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    a = parse_args(argv)
    train_dir, model_dir, ckpt = Path(a.train_dir), Path(a.model_dir), Path(a.ckpt_dir)
    manifest = checked_manifest(train_dir)
    recs = read_jsonl(train_dir / "train.jsonl")
    val_recs = read_jsonl(Path(a.val_dir) / "val.jsonl")[: a.val_max]

    import torch
    from transformers import AutoTokenizer

    torch.manual_seed(0)
    tok = AutoTokenizer.from_pretrained(a.base)
    pad_id = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
    data = encode_all(tok, recs, val_recs, a.max_len)
    t = make_training(load_model(a), data, a, pad_id)
    start_ep = resume(t, ckpt)

    torch.cuda.reset_peak_memory_stats()
    t0, t.step = time.perf_counter(), (start_ep - 1) * t.per_epoch
    print(f"trainable {t.trainable:,} of {t.total:,} params; {t.steps_total} steps; val loss before "
          f"{t.vals[0]['val_loss']}", flush=True)
    t.model.train()
    for ep in range(start_ep, a.epochs + 1):
        train_epoch(t, ep, t0)
        t.vals.append({"epoch": ep, "val_loss": val_loss(t)})
        print(f"epoch {ep} val loss {t.vals[-1]['val_loss']}", flush=True)
        if ckpt.parent.exists():
            t.model.save_pretrained(ckpt / "adapter")
            (ckpt / "state.json").write_text(json.dumps({"epoch": ep, "curve": t.curve, "vals": t.vals}),
                                             encoding="utf-8")

    secs = time.perf_counter() - t0
    out = model_dir / "adapter"
    t.model.save_pretrained(out)
    tok.save_pretrained(out)
    meta = training_meta(a, manifest, t, secs)
    (model_dir / "training_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"saved {out} in {secs / 60:.1f} min; final val loss {t.vals[-1]['val_loss']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
