# LoRA fine-tuning comparison (activity classification)

Can a small local model (Qwen2.5 1.5B, 4-bit, run with [MLX](https://github.com/ml-explore/mlx) on an Apple-silicon Mac) fine-tuned with LoRA on the expert's labels classify activities as well as DeepSeek does in CRADLE? If yes, classification could run offline with no API cost and no data leaving the computer.

**LoRA in one line:** instead of retraining all the model's weights, train two small matrices added beside some layers (a few MB) — like adding sticky notes to a textbook instead of rewriting it.

**Fair test:** the split is by contract, not by row (activities in one contract are near copies of each other). The test set also reports the activities whose name never appears in training — what a new contract really looks like. DeepSeek is not called again: its results on the same test activities come from the saved classification evaluation (`outputs/classification_eval.csv`).

Current split (seed 12): 13 training, 2 validation and 6 test contracts; 278 / 135 / 218 distinct activities, 46 of the test ones not seen in training. On those 218, DeepSeek gets both labels right for **95.0%** (93.5% on the unseen ones).

## Run (on the Mac, from the repository root)

```bash
# 1. data (private: written to data/private/lora/, not in Git)
uv run scripts/lora/prepare_data.py

# 2. the model as it is, for comparison (downloads about 1 GB the first time)
uv run --with mlx-lm scripts/lora/evaluate.py

# 3. LoRA training (a few minutes to about half an hour, depending on the chip)
uv run --with mlx-lm mlx_lm.lora --model mlx-community/Qwen2.5-1.5B-Instruct-4bit \
  --train --data data/private/lora --iters 400 --batch-size 4 --adapter-path outputs/lora_adapter

# 4. the fine-tuned model
uv run --with mlx-lm scripts/lora/evaluate.py --adapter outputs/lora_adapter
```

Each evaluation prints Tier 1, scope and both-right accuracy, the unseen subset, invalid answers and seconds per activity, next to DeepSeek on the same activities, and keeps the results in `outputs/lora_eval.json`. Add `--publish` to the last run to write the summary (numbers only) to `docs/evaluation/lora.json`.
