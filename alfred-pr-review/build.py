#!/usr/bin/env python3
import plistlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parent
dist = root / "dist"
dist.mkdir(exist_ok=True)
archive = dist / "PR Review.alfredworkflow"

# The Review and Re-review prompt settings in Alfred default to the built-in prompt files.
info_path = root / "workflow/info.plist"
info = plistlib.loads(info_path.read_bytes())
for item in info["userconfigurationconfig"]:
    if item["variable"] in ("review_prompt", "rereview_prompt"):
        item["config"]["default"] = (root / "workflow/Review.alfredui" / f"{item['variable'][:-7]}.md").read_text().strip()
info_path.write_bytes(plistlib.dumps(info))

with ZipFile(archive, "w", ZIP_DEFLATED) as package:
    for name in ("info.plist", "icon.png", "Review.alfredui/ui.json",
                 "Review.alfredui/review.py", "Review.alfredui/github_activity.py", "Review.alfredui/review.md",
                 "Review.alfredui/rereview.md"):
        package.write(root / "workflow" / name, name)

print(archive)
