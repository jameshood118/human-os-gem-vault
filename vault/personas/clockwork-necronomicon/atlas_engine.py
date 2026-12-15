import argparse
import glob
import hashlib
import json
import os
import platform
import random
import subprocess
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
TARGET_DIR = BASE_DIR / "incoming"
CONFIG_DIR = BASE_DIR / "configs"
RECLAMATION_RAW_DIR = BASE_DIR / "reclamation" / "raw"
SOURCE_PANELS_DIR = BASE_DIR / "assets" / "source-panels"
SOURCE_PAGES_DIR = BASE_DIR / "assets" / "source-pages"
ATLAS_MANIFEST_PATH = BASE_DIR / "atlas_manifest.json"
TARDIS_CLOSET_PATH = BASE_DIR / "tardis_closet.json"

VALID_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")
CLOSET_COMPARTMENTS = [
    "analog_wasteland",
    "90s_tech_scavenger",
    "hedge_witch_sanctuary",
    "cosmic_root_study",
    "street_recon",
    "doctors_pockets",
]


def sha256_file(filepath: Path) -> str:
    h = hashlib.sha256()
    with filepath.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def strip_image_exif_if_available(filepath: Path) -> bool:
    """Strips EXIF/GPS metadata in place if Pillow is installed; returns True if stripped."""
    try:
        from PIL import Image

        with Image.open(filepath) as img:
            if not img.info.get("exif"):
                return False
            clean = Image.new(img.mode, img.size)
            clean.putdata(list(img.getdata()))
            clean.save(filepath)
        return True
    except Exception:
        return False


def infer_entity_prefix(filename: str) -> str:
    lower = filename.lower()
    for prefix in ("ue_", "jg_", "cd_", "em_", "rita_", "britt_"):
        if lower.startswith(prefix):
            return prefix.rstrip("_")
    if "shieldmaiden" in lower:
        return "em"
    if "structuralsorcerer" in lower or "cassie" in lower:
        return "cd"
    if "sentinel" in lower or "rita" in lower:
        return "rita"
    if "uncle_entity" in lower:
        return "ue"
    return "unassigned"


def load_json_or_default(path: Path, default_obj: dict) -> dict:
    if path.exists() and path.stat().st_size > 0:
        return json.loads(path.read_text(encoding="utf-8"))
    return default_obj


def scan_and_index_canon() -> dict:
    """Non-destructively indexes source-panels, source-pages, incoming, and Matter Reclamation props."""
    RECLAMATION_RAW_DIR.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    manifest_records = []
    scan_roots = [
        ("source_panel", SOURCE_PANELS_DIR),
        ("source_page", SOURCE_PAGES_DIR),
        ("incoming_queue", TARGET_DIR),
        ("reclamation_raw", RECLAMATION_RAW_DIR),
    ]

    for bucket_name, folder in scan_roots:
        if not folder.exists():
            continue
        for item in sorted(folder.rglob("*")):
            if not item.is_file() or item.name.startswith(".") or item.name.endswith(":Zone.Identifier"):
                continue
            rel_path = str(item.relative_to(BASE_DIR))
            file_hash = sha256_file(item)
            exif_stripped = False
            if bucket_name == "reclamation_raw" and item.suffix.lower() in VALID_IMAGE_EXTS:
                exif_stripped = strip_image_exif_if_available(item)

            manifest_records.append(
                {
                    "id": f"ATLAS-{file_hash[:12].upper()}",
                    "bucket": bucket_name,
                    "entity_prefix": infer_entity_prefix(item.name),
                    "filename": item.name,
                    "relative_path": rel_path,
                    "size_bytes": item.stat().st_size,
                    "sha256": file_hash,
                    "exif_stripped": exif_stripped,
                }
            )

    manifest_payload = {
        "schema_version": "1.0.0",
        "generated_at": now_iso,
        "total_indexed_assets": len(manifest_records),
        "assets": manifest_records,
    }
    ATLAS_MANIFEST_PATH.write_text(
        json.dumps(manifest_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    closet_data = load_json_or_default(
        TARDIS_CLOSET_PATH,
        {
            "schema_version": "1.0.0",
            "protocol": "Homer_Gaines_Deidentified_Prop_Reclamation",
            "compartments": CLOSET_COMPARTMENTS,
            "props": [],
        },
    )
    existing_by_hash = {p["sha256"]: p for p in closet_data.get("props", []) if "sha256" in p}

    new_props = 0
    for rec in manifest_records:
        if rec["bucket"] != "reclamation_raw":
            continue
        if rec["sha256"] in existing_by_hash:
            continue
        prop_id = f"PROP-{rec['sha256'][:10].upper()}"
        existing_by_hash[rec["sha256"]] = {
            "prop_id": prop_id,
            "sha256": rec["sha256"],
            "compartment": "doctors_pockets",
            "status": "NEEDS_HOMER_GAINES_ALT_TEXT",
            "homer_gaines_alt_text": (
                f"De-identified physical scavenger artifact ({rec['filename']}); "
                "replace with pure visual-structural prop description before comic injection."
            ),
            "tags": ["reclaimed_artifact", "pii_stripped"],
            "added_at": now_iso,
        }
        new_props += 1

    closet_data["props"] = sorted(existing_by_hash.values(), key=lambda x: x["prop_id"])
    TARDIS_CLOSET_PATH.write_text(
        json.dumps(closet_data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    print(f"[+] Atlas Manifest synced: {len(manifest_records)} assets indexed -> {ATLAS_MANIFEST_PATH.name}")
    print(f"[+] TARDIS Closet synced: {len(closet_data['props'])} total props ({new_props} new) -> {TARDIS_CLOSET_PATH.name}")
    return manifest_payload


def pocket_pull(theme: str | None = None, count: int = 2) -> list[dict]:
    """Randomly draws thematically appropriate, PII-free props from the TARDIS Closet / Doctor's Pockets."""
    closet_data = load_json_or_default(TARDIS_CLOSET_PATH, {"props": []})
    props = closet_data.get("props", [])
    if theme:
        themed = [p for p in props if p.get("compartment") == theme or theme in p.get("tags", [])]
        pool = themed if themed else props
    else:
        pool = props

    if not pool:
        print("[*] TARDIS Closet is currently empty. Drop real-world prop photos into reclamation/raw/ and run --scan.")
        return []

    chosen = random.sample(pool, k=min(count, len(pool)))
    print(f"[+] Doctor's Pocket Pull ({len(chosen)} item(s)):")
    for item in chosen:
        print(f"    * [{item['prop_id']}] ({item['compartment']}): {item['homer_gaines_alt_text']}")
    return chosen


def load_cartridge():
    """Scans the config folder and lets the user pick a Reality."""
    if not CONFIG_DIR.exists():
        print(f"CRITICAL ERROR: '{CONFIG_DIR}' folder missing.")
        return None

    cartridges = sorted(glob.glob(str(CONFIG_DIR / "*.json")))
    if not cartridges:
        print(f"NO CARTRIDGES FOUND in {CONFIG_DIR}.")
        return None

    print("\nATLAS INTERFACE: SELECT TRAVELER IDENTITY")
    print("=" * 50)
    for idx, cart in enumerate(cartridges):
        print(f"{idx + 1}: {os.path.basename(cart)}")

    try:
        selection_input = input("\nSelect Identity ID > ")
        if not selection_input.strip():
            return None
        selection = int(selection_input) - 1
        if selection < 0 or selection >= len(cartridges):
            raise ValueError
        with open(cartridges[selection], "r", encoding="utf-8") as f:
            data = json.load(f)
            print(f"\nREALITY LOADED: {data.get('traveler_name', 'Unknown')}")
            return data
    except (ValueError, IndexError):
        print("Invalid Selection. Rebooting...")
        return None


def open_file(filepath: str):
    """Opens the image in the default OS viewer."""
    try:
        if platform.system() == "Windows":
            os.startfile(filepath)
        elif platform.system() == "Darwin":
            subprocess.call(("open", filepath))
        else:
            try:
                subprocess.call(("xdg-open", filepath))
            except FileNotFoundError:
                print(f"   (Preview: {os.path.basename(filepath)})")
    except Exception as e:
        print(f"Error opening file: {e}")


def run_interactive_atlas():
    config = load_cartridge()
    if not config:
        return

    prefix = config.get("file_prefix", "atlas")
    nodes = config.get("nodes", {})
    traveler_name = config.get("traveler_name", "Unknown Traveler")

    if not TARGET_DIR.exists():
        print(f"ERROR: Incoming folder not found at: {TARGET_DIR}")
        return

    files = [
        f.name
        for f in sorted(TARGET_DIR.iterdir())
        if f.is_file() and f.suffix.lower() in VALID_IMAGE_EXTS
    ]
    files_to_process = [f for f in files if not f.startswith(prefix + "_")]

    print(f"\nSYSTEM AUDIT: {len(files_to_process)} Unsorted Artifacts Detected")
    print(f"   Looking in: {TARGET_DIR}")
    print(f"   Filtering out prefix: {prefix}_")

    if not files_to_process:
        print("   Mission Accomplished. No new artifacts found.")
        return

    input("Press ENTER to begin processing...")

    for filename in files_to_process:
        full_path = TARGET_DIR / filename
        open_file(str(full_path))

        print("\n" + "=" * 50)
        print(f"ARTIFACT: {filename}")
        print(f"PILOT: {traveler_name}")
        print("-" * 30)
        for key in sorted(nodes.keys()):
            print(f"{key}: {nodes[key]['desc']}")
        print("-" * 30)
        print("s: Skip | q: Quit")
        print("=" * 50)

        choice = input("Select Pathway > ").lower().strip()
        if choice == "q":
            print("Aborted.")
            break
        if choice == "s":
            print("Skipping...")
            continue

        if choice in nodes:
            tag = nodes[choice]["tag"]
            new_filename = f"{prefix}_{tag}_{filename}"
            new_full_path = TARGET_DIR / new_filename
            try:
                full_path.rename(new_full_path)
                print(f"VERIFIED: Renamed to -> {new_filename}")
            except OSError as e:
                print(f"ERROR: {e}")
        else:
            print("Invalid Pathway.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Clockwork Necronomicon Atlas Engine & TARDIS Closet")
    parser.add_argument("--scan", action="store_true", help="Non-destructively index panels, pages, and reclamation props")
    parser.add_argument("--pocket-pull", action="store_true", help="Randomly pull thematic props from TARDIS Closet")
    parser.add_argument("--theme", type=str, default=None, help="Compartment or tag filter for --pocket-pull")
    parser.add_argument("--count", type=int, default=2, help="Number of props to draw during --pocket-pull")
    args = parser.parse_args()

    if args.scan:
        scan_and_index_canon()
    elif args.pocket_pull:
        pocket_pull(theme=args.theme, count=args.count)
    else:
        run_interactive_atlas()
