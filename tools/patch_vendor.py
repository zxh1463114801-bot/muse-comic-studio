"""Small repeatable integration patches for the verified AutoManga revision."""

import os
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / "vendor" / "TT_AutoManga"

PROJECT_LINK = """  // MUSE_WORKBENCH_PROJECT_LINK: load the explicitly linked workbench project.
  useEffect(() => {
    const projectId = new URLSearchParams(window.location.search).get('project');
    if (!projectId || !/^[a-zA-Z0-9-]+$/.test(projectId)) return;
    const store = useProjectStore.getState();
    store.loadProjectWithImages(projectId).then(() => {
      store.setComposerProjectId(projectId);
      store.setActiveTab('composer');
    });
  }, []);

"""


def write(target, original, content, backup_name):
    backup = ROOT / "vendor" / backup_name
    if not backup.exists():
        shutil.copy2(target, backup)
    temporary = target.with_suffix(target.suffix + ".workbench-tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, target)


def main():
    prompting = VENDOR / "backend" / "prompting.py"
    source = prompting.read_text(encoding="utf-8")
    if not re.search(r"^import logging\b", source, flags=re.M):
        write(prompting, source, "import logging\n" + source, "tt_prompting.py.upstream.bak")
    entry = VENDOR / "frontend" / "src" / "App.tsx"
    source = entry.read_text(encoding="utf-8")
    if "MUSE_WORKBENCH_PROJECT_LINK" not in source:
        anchor = "  const renderTab = () => {"
        if source.count(anchor) != 1:
            raise RuntimeError("AutoManga App.tsx changed; cannot apply project-link patch safely")
        updated = source.replace(anchor, PROJECT_LINK + anchor)
        updated = updated.replace(
            "language: data.language || 'en',",
            "language: new URLSearchParams(window.location.search).get('lang') === 'zh' ? 'zh' : data.language || 'en',",
        )
        write(entry, source, updated, "tt_App.tsx.upstream.bak")
    print("AutoManga integration patches applied.")


if __name__ == "__main__":
    main()
