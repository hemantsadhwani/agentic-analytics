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
from pathlib import Path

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


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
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
    a = ap.parse_args(argv)

    train_dir, model_dir, ckpt = Path(a.train_dir), Path(a.model_dir), Path(a.ckpt_dir)
    manifest = json.loads((train_dir / "manifest.json").read_text(encoding="utf-8"))
    got = sha256(train_dir / "train.jsonl")
    if got != manifest["sha256"]:
        raise SystemExit(f"train.jsonl sha256 {got} does not match the manifest {manifest['sha256']}")
    recs = read_jsonl(train_dir / "train.jsonl")
    val_recs = read_jsonl(Path(a.val_dir) / "val.jsonl")[: a.val_max]

    import peft
    import torch
    import transformers
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training, set_peft_model_state_dict
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    torch.manual_seed(0)

    tok = AutoTokenizer.from_pretrained(a.base)
    pad_id = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
    enc = [encode(tok, r, a.max_len) for r in recs]
    too_long = sum(e is None for e in enc)
    train = [e for e in enc if e is not None]
    val = [e for e in (encode(tok, r, a.max_len) for r in val_recs) if e is not None]
    lens = sorted(len(e["input_ids"]) for e in train)
    print(f"train {len(train)} (too long {too_long}), val {len(val)}; tokens median "
          f"{lens[len(lens) // 2]}, max {lens[-1]}", flush=True)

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
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.0)
    per_epoch = math.ceil(len(train) / a.batch)
    steps_total = per_epoch * a.epochs
    warm = max(1, int(0.05 * steps_total))
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: (s + 1) / warm if s < warm else
        0.5 * (1 + math.cos(math.pi * (s - warm) / max(1, steps_total - warm))))

    def loss_of(ids, lab, att) -> torch.Tensor:
        ids_t = torch.tensor(ids, device="cuda")
        lab_t = torch.tensor(lab, device="cuda")
        att_t = torch.tensor(att, device="cuda")
        with torch.autocast("cuda", dtype=torch.bfloat16):
            return model(input_ids=ids_t, attention_mask=att_t, labels=lab_t).loss

    def val_loss() -> float | None:
        if not val:
            return None
        model.eval()
        tot, n = 0.0, 0
        with torch.no_grad():
            for ids, lab, att in batches(val, a.batch, pad_id, None):
                tot += float(loss_of(ids, lab, att)) * len(ids)
                n += len(ids)
        model.train()
        return round(tot / n, 4)

    # resume after a spot interruption: the adapter of the last finished epoch
    start_ep, curve, vals = 1, [], []
    state_file = ckpt / "state.json"
    if state_file.exists():
        st = json.loads(state_file.read_text(encoding="utf-8"))
        from safetensors.torch import load_file
        set_peft_model_state_dict(model, load_file(str(ckpt / "adapter" / "adapter_model.safetensors")))
        start_ep, curve, vals = st["epoch"] + 1, st["curve"], st["vals"]
        for _ in range((start_ep - 1) * per_epoch):
            sched.step()
        print(f"resumed after epoch {st['epoch']} from the checkpoint", flush=True)
    else:
        vals = [{"epoch": 0, "val_loss": val_loss()}]

    torch.cuda.reset_peak_memory_stats()
    t0, step = time.perf_counter(), (start_ep - 1) * per_epoch
    print(f"trainable {trainable:,} of {total:,} params; {steps_total} steps; val loss before "
          f"{vals[0]['val_loss']}", flush=True)
    model.train()
    for ep in range(start_ep, a.epochs + 1):
        ep_rng = random.Random(ep)
        for ids, lab, att in batches(train, a.batch, pad_id, ep_rng):
            loss = loss_of(ids, lab, att)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            opt.step()
            sched.step()
            opt.zero_grad(set_to_none=True)
            step += 1
            curve.append({"step": step, "loss": round(float(loss), 4)})
            if step % 10 == 0 or step == steps_total:
                print(f"  epoch {ep} step {step}/{steps_total} loss {float(loss):.4f} "
                      f"{time.perf_counter() - t0:.0f}s peak "
                      f"{torch.cuda.max_memory_allocated() / 2**30:.2f} GiB", flush=True)
        vals.append({"epoch": ep, "val_loss": val_loss()})
        print(f"epoch {ep} val loss {vals[-1]['val_loss']}", flush=True)
        if ckpt.parent.exists():
            model.save_pretrained(ckpt / "adapter")
            state_file.write_text(json.dumps({"epoch": ep, "curve": curve, "vals": vals}),
                                  encoding="utf-8")

    secs = time.perf_counter() - t0
    out = model_dir / "adapter"
    model.save_pretrained(out)
    tok.save_pretrained(out)
    meta = {
        "base": a.base, "tag": a.tag, "dataset_sha256": manifest["sha256"],
        "dataset_rows": manifest.get("rows"), "subset": manifest.get("subset"),
        "train_examples": len(train), "val_examples": len(val), "too_long_skipped": too_long,
        "epochs": a.epochs, "steps": step, "batch": a.batch, "lr": a.lr, "lora_r": a.r,
        "lora_alpha": a.alpha, "lora_dropout": 0.05, "target_modules": TARGETS,
        "quant": "4-bit NF4, double quant, bf16 compute", "trainable_params": trainable,
        "total_params": total, "max_len": a.max_len,
        "token_lengths": {"median": lens[len(lens) // 2], "max": lens[-1]},
        "seconds": round(secs, 1),
        "peak_vram_allocated_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        "gpu": torch.cuda.get_device_name(0), "loss_curve": curve, "val_loss": vals,
        "versions": {"torch": torch.__version__, "transformers": transformers.__version__,
                     "peft": peft.__version__},
    }
    (model_dir / "training_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"saved {out} in {secs / 60:.1f} min; final val loss {vals[-1]['val_loss']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
