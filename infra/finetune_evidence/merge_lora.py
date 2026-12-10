"""Merge a LoRA adapter into the 16-bit base, on the GPU box, so vLLM can serve it as a plain model.

    python merge_lora.py /opt/models/bf16 /opt/adapters/reader-full /opt/models/merged
"""

import sys

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

base, adapter, dst = sys.argv[1], sys.argv[2], sys.argv[3]
model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=torch.bfloat16, device_map="auto")
model = PeftModel.from_pretrained(model, adapter).merge_and_unload()
model.save_pretrained(dst)
AutoTokenizer.from_pretrained(base).save_pretrained(dst)
print("merged", dst)
