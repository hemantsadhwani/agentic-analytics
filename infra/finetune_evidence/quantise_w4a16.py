"""4-bit weights, 16-bit activations (W4A16) with llm-compressor, on the GPU box.

Weight-only, round-to-nearest, group size 128, no calibration data (the quickest correct recipe;
GPTQ or AWQ with calibration would keep a little more accuracy). lm_head stays 16-bit. vLLM serves
the result (compressed-tensors format) with its Marlin kernels on the A10G.

    python quantise_w4a16.py /opt/models/bf16 /opt/models/w4a16
"""

import sys

from llmcompressor import oneshot
from llmcompressor.modifiers.quantization import QuantizationModifier
from transformers import AutoModelForCausalLM, AutoTokenizer

src, dst = sys.argv[1], sys.argv[2]
model = AutoModelForCausalLM.from_pretrained(src, torch_dtype="auto", device_map="auto")
tokenizer = AutoTokenizer.from_pretrained(src)
oneshot(model=model, recipe=QuantizationModifier(targets="Linear", scheme="W4A16", ignore=["lm_head"]))
model.save_pretrained(dst, save_compressed=True)
tokenizer.save_pretrained(dst)
print("saved", dst)
