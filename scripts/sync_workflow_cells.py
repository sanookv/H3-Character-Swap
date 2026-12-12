"""Bundle repository workflows into the standalone launcher and Colab cells.

Run after changing a workflow JSON or the shared launcher body. Each notebook
cell carries its own bundled workflow graph(s) so opening the notebook on Colab
does not require a checkout or a second network download.
Use --check in validation to detect stale cells/assets without changing files.
"""
import argparse
import ast
import base64
import hashlib
import json
from pathlib import Path
import re
import textwrap
import zlib

ROOT = Path(__file__).resolve().parents[1]
IMPORT_MARKER = "from pathlib import Path\n"
BUNDLE_START = "# BEGIN GENERATED WORKFLOW BUNDLE\n"
BUNDLE_END = "# END GENERATED WORKFLOW BUNDLE\n"


def assignment(source, name):
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise ValueError(f"Missing {name}")


def bundle_source(files):
    lines = [BUNDLE_START.rstrip(), "WORKFLOW_BUNDLE = {"]
    for filename in sorted(set(files)):
        # Normalize Git's platform-dependent line endings before hashing/bundling.
        data = (ROOT / filename).read_text(encoding="utf-8").encode("utf-8")
        graph = json.loads(data)
        if not isinstance(graph.get("nodes"), list):
            raise ValueError(f"Not a UI workflow: {filename}")
        encoded = base64.b64encode(zlib.compress(data, 9)).decode("ascii")
        lines.extend([
            f"    {filename!r}: {{",
            f"        'sha256': {hashlib.sha256(data).hexdigest()!r},",
            "        'zlib_base64': (",
            *(f"            {chunk!r}" for chunk in textwrap.wrap(encoded, 120)),
            "        ),", "    },",
        ])
    return "\n".join([*lines, "}", BUNDLE_END.rstrip(), ""])


def replace_bundle(header, files):
    header = re.sub(re.escape(BUNDLE_START) + r".*?" + re.escape(BUNDLE_END),
                    "", header, flags=re.S)
    hint = "#@markdown เมื่อเปิดลิงก์และกรอกรหัสผ่าน ComfyUI จะเปิด workflow ของเซลล์นี้ให้อัตโนมัติ"
    header = header.replace(hint + "\n", "")
    return header.rstrip() + "\n" + hint + "\n\n" + bundle_source(files) + "\n"


def synchronize(check=False):
    launcher = ROOT / "H3_Character_Swap.py"
    source = launcher.read_text(encoding="utf-8")
    mapping = assignment(source, "WORKFLOW_FILES")

    def files_for(profile):
        files = []
        for item in re.split(r"[\s,;]+", profile.strip().lower()):
            entry = mapping.get(item)
            if not entry:
                continue
            candidates = (entry,) if isinstance(entry, str) else entry
            for filename in candidates:
                if filename not in files:
                    files.append(filename)
        return files

    header, body = source.split(IMPORT_MARKER, 1)
    all_files = [filename for profile in mapping for filename in files_for(profile)]
    updated_source = replace_bundle(header, all_files) + IMPORT_MARKER + body
    notebook = ROOT / "H3_Character_Swap.ipynb"
    raw = notebook.read_text(encoding="utf-8")
    nb = json.loads(raw)
    sources = iter([cell for cell in nb["cells"] if "source" in cell])
    count = 0

    def replace_source(match):
        nonlocal count
        cell = next(sources)
        if cell["cell_type"] != "code":
            return match[0]
        old = "".join(cell["source"])
        if IMPORT_MARKER not in old or "workflow_profile" not in old:
            compile(old, cell["metadata"].get("id", "utility_cell"), "exec")
            return match[0]
        cell_header = old.split(IMPORT_MARKER, 1)[0]
        profile = assignment(old, "workflow_profile")
        new = replace_bundle(cell_header, files_for(profile)) + IMPORT_MARKER + body
        compile(new, cell["metadata"].get("id", "cell"), "exec")
        count += 1
        indent = match["indent"]
        encoded = json.dumps(new.splitlines(keepends=True), ensure_ascii=False, indent=10)
        encoded = encoded.replace("\n", "\n" + indent)
        return indent + '"source": ' + encoded

    # Change source arrays only; retain cell IDs, metadata, outputs and formatting.
    updated_nb = re.sub(r'(?m)^(?P<indent> +)"source": \[\n.*?^\s*\]',
                        replace_source, raw, flags=re.S)
    expected_workflow_cells = sum(
        c["cell_type"] == "code" and IMPORT_MARKER in "".join(c.get("source", [])) and "workflow_profile" in "".join(c.get("source", []))
        for c in nb["cells"]
    )
    if count != expected_workflow_cells:
        raise RuntimeError("Notebook source matching failed")
    json.loads(updated_nb)
    stale = []
    for path, previous, updated in ((launcher, source, updated_source), (notebook, raw, updated_nb)):
        if previous != updated:
            stale.append(path.name)
            if not check:
                with path.open("w", encoding="utf-8", newline="\r\n") as output:
                    output.write(updated)
    if check and stale:
        raise SystemExit("Stale generated files: " + ", ".join(stale))
    print(f"{'Checked' if check else 'Synchronized'} {count} workflow cells and bundled assets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    synchronize(parser.parse_args().check)
