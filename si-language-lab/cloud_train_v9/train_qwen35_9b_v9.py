"""Cloud GPU BF16 LoRA SFT + DPO Training Script for Si V9 (Qwen3.5-9B Unified Multimodal).

Designed for a single NVIDIA L4 (24 GB VRAM) or A100 (40/80 GB VRAM) on GCP:
  - Uses Unsloth FastVisionModel with BF16 LoRA (load_in_4bit=False) to prevent
    quantization drift on Qwen3.5's hybrid Gated DeltaNet architecture.
  - Stage 1: Joint Text + Desktop-Screen Vision SFT (language + projector focused;
    vision backbone frozen by default so native screen OCR stays 100% intact).
  - Stage 2: DPO preference alignment (beta=0.1, lr=5e-6, 1 epoch).
  - Stage 3: Merge LoRA and export Q4_K_M GGUF + mmproj for local Ollama 0.40+.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess


def load_jsonl(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_joint_sft_records(data_dir: pathlib.Path) -> list[dict]:
    """Convert v9_text_sft.jsonl + v9_vision_sft.jsonl into Unsloth vision conversation format."""
    from PIL import Image

    records: list[dict] = []

    text_rows = load_jsonl(data_dir / "v9_text_sft.jsonl")
    for r in text_rows:
        conv = []
        for m in r["messages"]:
            conv.append({"role": m["role"], "content": [{"type": "text", "text": m["content"]}]})
        records.append({"messages": conv})

    vis_rows = load_jsonl(data_dir / "v9_vision_sft.jsonl")
    for r in vis_rows:
        img_rel = r.get("image_rel")
        img_path = (data_dir / img_rel) if img_rel else pathlib.Path(r["image"])
        if not img_path.is_file():
            continue
        img = Image.open(img_path).convert("RGB")
        conv = []
        for m in r["messages"]:
            if m["role"] == "user" and m.get("images"):
                conv.append({
                    "role": "user",
                    "content": [
                        {"type": "image", "image": img},
                        {"type": "text", "text": m["content"]},
                    ],
                })
            else:
                conv.append({"role": m["role"], "content": [{"type": "text", "text": m["content"]}]})
        records.append({"messages": conv})

    return records


def main() -> int:
    ap = argparse.ArgumentParser(description="Train Si V9 on Qwen3.5-9B (BF16 LoRA SFT + DPO)")
    ap.add_argument("--data-dir", required=True, help="Directory containing v9_*.jsonl and images/")
    ap.add_argument("--output-dir", default="/tmp/si_v9_out")
    ap.add_argument("--base-model", default="unsloth/Qwen3.5-9B")
    ap.add_argument("--epochs", type=int, default=2)
    ap.add_argument("--lr", type=float, default=1.5e-4)
    ap.add_argument("--dpo-lr", type=float, default=5e-6)
    ap.add_argument("--dpo-beta", type=float, default=0.1)
    ap.add_argument("--finetune-vision", action="store_true", help="Also adapt vision encoder layers")
    ap.add_argument("--skip-dpo", action="store_true")
    ap.add_argument("--gcs-dest", default="", help="Optional gs://bucket/v9 destination for GGUF upload")
    args = ap.parse_args()

    import torch
    from datasets import Dataset
    from trl import DPOConfig, DPOTrainer, SFTConfig, SFTTrainer
    from unsloth import FastVisionModel
    from unsloth.trainer import UnslothVisionDataCollator

    data_dir = pathlib.Path(args.data_dir)
    out_dir = pathlib.Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f">>> [1/4] Loading {args.base_model} in BF16 (no 4-bit drift) ...", flush=True)
    model, tokenizer = FastVisionModel.from_pretrained(
        model_name=args.base_model,
        load_in_4bit=False,
        use_gradient_checkpointing="unsloth",
    )

    model = FastVisionModel.get_peft_model(
        model,
        finetune_vision_layers=bool(args.finetune_vision),
        finetune_language_layers=True,
        finetune_attention_modules=True,
        finetune_mlp_modules=True,
        r=16,
        lora_alpha=16,
        lora_dropout=0.0,
        bias="none",
        random_state=20261223,
    )

    print(">>> [2/4] Stage 1: Joint Text + Desktop-Screen Vision SFT ...", flush=True)
    sft_records = build_joint_sft_records(data_dir)
    print(f"    Loaded {len(sft_records)} joint SFT records", flush=True)
    FastVisionModel.for_training(model)

    sft_trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        data_collator=UnslothVisionDataCollator(model, tokenizer),
        train_dataset=sft_records,
        args=SFTConfig(
            output_dir=str(out_dir / "sft_ckpt"),
            per_device_train_batch_size=1,
            gradient_accumulation_steps=8,
            num_train_epochs=args.epochs,
            learning_rate=args.lr,
            lr_scheduler_type="cosine",
            warmup_ratio=0.06,
            bf16=True,
            logging_steps=10,
            save_strategy="epoch",
            remove_unused_columns=False,
            dataset_text_field="",
            dataset_kwargs={"skip_prepare_dataset": True},
            max_seq_length=2048,
            report_to="none",
        ),
    )
    sft_trainer.train()
    model.save_pretrained(str(out_dir / "adapter_sft"))
    tokenizer.save_pretrained(str(out_dir / "adapter_sft"))

    if not args.skip_dpo and (data_dir / "v9_dpo_pairs.jsonl").is_file():
        print(">>> [3/4] Stage 2: DPO Preference Alignment ...", flush=True)
        dpo_rows = load_jsonl(data_dir / "v9_dpo_pairs.jsonl")
        dpo_ds = Dataset.from_list([
            {"prompt": r["prompt"], "chosen": r["chosen"], "rejected": r["rejected"]}
            for r in dpo_rows
        ])
        dpo_trainer = DPOTrainer(
            model=model,
            ref_model=None,
            processing_class=tokenizer,
            train_dataset=dpo_ds,
            args=DPOConfig(
                output_dir=str(out_dir / "dpo_ckpt"),
                per_device_train_batch_size=1,
                gradient_accumulation_steps=8,
                num_train_epochs=1,
                learning_rate=args.dpo_lr,
                beta=args.dpo_beta,
                bf16=True,
                logging_steps=5,
                save_strategy="no",
                report_to="none",
            ),
        )
        dpo_trainer.train()
        model.save_pretrained(str(out_dir / "adapter_v9_final"))
        tokenizer.save_pretrained(str(out_dir / "adapter_v9_final"))

    print(">>> [4/4] Merging & Exporting GGUF (Q4_K_M + mmproj) ...", flush=True)
    gguf_dir = out_dir / "gguf_export"
    gguf_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained_gguf(
        str(gguf_dir),
        tokenizer,
        quantization_method="q4_k_m",
    )

    if args.gcs_dest:
        dest = args.gcs_dest.rstrip("/")
        print(f">>> Uploading exported GGUF artifacts to {dest}/ ...", flush=True)
        subprocess.run(["gcloud", "storage", "cp", "-r", str(gguf_dir), f"{dest}/"], check=True)

    print(">>> DONE! Remember to immediately delete/stop this cloud GPU VM!", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
