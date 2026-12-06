"""Regenerate samples/: design JSON, PDF and PNGs from the demo brief, offline."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flyer.design import DEFAULT_THEMES, apply_ops
from flyer.extract import extract
from flyer.render import export_pdf, preview_png

BRIEF = ("Make an A5 flyer for a Rotterdam repair café, Saturday 12 June, 10:00–14:00, free entry. "
         "Bring one broken household item.")
OUT = Path(__file__).resolve().parent.parent / "samples"
OUT.mkdir(exist_ok=True)

design = extract(BRIEF)["design"]
(OUT / "repair_cafe.brief.txt").write_text(BRIEF + "\n", encoding="utf-8")
(OUT / "repair_cafe.design.json").write_text(json.dumps(design, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
(OUT / "repair_cafe.pdf").write_bytes(export_pdf(design)[0])
(OUT / "repair_cafe.png").write_bytes(preview_png(design, 1.4))

frame, _ = apply_ops(design, [{"op": "set", "path": "template", "value": "frame"}] +
                     [{"op": "set", "path": f"theme.{k}", "value": v} for k, v in DEFAULT_THEMES["frame"].items()])
(OUT / "repair_cafe.frame.pdf").write_bytes(export_pdf(frame)[0])
(OUT / "repair_cafe.frame.png").write_bytes(preview_png(frame, 1.4))

followup = apply_ops(design, [{"op": "set", "path": "event.start_time", "value": "11:00"}])[0]
(OUT / "repair_cafe.after-followup.pdf").write_bytes(export_pdf(followup)[0])
print("wrote", sorted(p.name for p in OUT.iterdir()))
