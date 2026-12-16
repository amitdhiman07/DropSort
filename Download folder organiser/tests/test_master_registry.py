"""Validation suite (EXT-01..EXT-28) & nested folder integration tests for the Master Extension Database."""

from __future__ import annotations

import io
import os
from pathlib import Path
from unittest.mock import patch

from dropsort.classifier import classify_file, inspect_file_route, preview_filename_route
from dropsort.config import DropSortConfig
from dropsort.extension_registry import evaluate_protection, get_extension_registry, resolve_extension
from dropsort.organizer import Organizer
from dropsort.storage import HistoryStore


def _make_pdf(path: Path, body: str) -> None:
    """Create a valid PDF containing real extractable text using a minimal PDF stream."""
    escaped = body.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream_data = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1", errors="replace")
    objects = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream_data)} >> stream\n".encode("ascii")
        + stream_data
        + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)
    xref_pos = buf.tell()
    buf.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(buf.getvalue())


def test_master_registry_static_quality_metrics() -> None:
    reg = get_extension_registry()
    assert len(reg.categories) == 23
    assert len(reg.standard_category_ids) == 15
    assert len(reg.professional_category_ids) == 8
    assert len(reg.subcategories) == 209
    assert len(reg.extensions) == 1029
    assert sum(1 for e in reg.extensions if e.mapping_status == "Default") == 913
    assert sum(1 for e in reg.extensions if e.default_enabled) == 630
    assert sum(1 for e in reg.extensions if e.mapping_status == "Conditional") == 47
    assert sum(1 for e in reg.extensions if e.mapping_status == "Protected") == 69
    assert sum(1 for e in reg.extensions if e.ambiguous) == 61
    assert sum(1 for e in reg.extensions if e.mime) == 359
    assert len(reg.protections) == 113
    assert len(reg.related_groups) == 16
    assert len(reg.special_rules) == 7

    # All Standard enabled by default; all Professional disabled by default
    cfg = DropSortConfig()
    for cid in reg.standard_category_ids:
        assert cfg.is_category_enabled(cid)
    for cid in reg.professional_category_ids:
        assert not cfg.is_category_enabled(cid)


def test_ext01_to_ext08_normalization_compound_duplicates_ambiguity_and_wait(tmp_path: Path) -> None:
    cfg = DropSortConfig(watch_dir=str(tmp_path), stability_wait_seconds=0, use_ocr_fallback=False)

    # EXT-01: Uppercase extension
    inv = tmp_path / "INVOICE.PDF"
    _make_pdf(inv, "Tax Invoice Amount Due")
    r01 = classify_file(inv, cfg)
    assert r01 is not None and r01.category == "PDFs" and r01.subcategory == "Invoices & Receipts"

    # EXT-02: Compound extension (.tar.gz before .gz)
    tgz = tmp_path / "dataset.tar.gz"
    tgz.write_bytes(b"tar-gz-bytes")
    r02 = classify_file(tgz, cfg)
    assert r02 is not None
    assert r02.category == "Archives"
    assert r02.subcategory == "Compound archives"
    assert r02.relative_folder == Path("Archives") / "Compound archives"

    # EXT-03: Duplicate defaults rejected cleanly without overwriting .zip -> Archives
    ok_dup, err_dup = cfg.add_custom_extension(".zip", "Tools & Installers")
    assert not ok_dup
    assert "conflict" in err_dup.lower()
    zip_f = tmp_path / "bundle.zip"
    zip_f.write_bytes(b"PK\x03\x04zip")
    assert classify_file(zip_f, cfg).category == "Archives"

    # EXT-04: Unknown extension left untouched / Review
    unk = tmp_path / "file.zzzunknown"
    unk.write_bytes(b"123")
    res04, act04, _ = inspect_file_route(unk, cfg)
    assert res04 is None and act04 == "unmatched"

    # EXT-05: No extension
    readme = tmp_path / "README"
    readme.write_text("hello", encoding="utf-8")
    res05, act05, _ = inspect_file_route(readme, cfg)
    assert res05 is None and act05 == "unmatched"

    # EXT-06: Ambiguous .ts distinguished via content, unresolved empty held in Review
    vid_ts = tmp_path / "clip.ts"
    vid_ts.write_bytes((b"\x47" + b"\x00" * 187) * 2)
    r06_v = classify_file(vid_ts, cfg)
    assert r06_v is not None and r06_v.category == "Videos" and r06_v.subcategory == "Camera and broadcast"

    code_ts = tmp_path / "source.ts"
    code_ts.write_text("export interface User { id: string }\nconst x: number = 1;\n", encoding="utf-8")
    r06_c = classify_file(code_ts, cfg)
    assert r06_c is not None and r06_c.category == "Code & Data" and r06_c.subcategory == "JavaScript and TypeScript"

    amb_ts = tmp_path / "ambig.ts"
    amb_ts.write_bytes(b"   ")
    res06_u, act06_u, _ = inspect_file_route(amb_ts, cfg)
    assert res06_u is None and act06_u == "review"

    # EXT-07: Misleading suffix Invoice.pdf.exe -> Windows installers, NEVER PDFs
    fake_exe = tmp_path / "Invoice.pdf.exe"
    fake_exe.write_bytes(b"MZexecutable")
    r07 = classify_file(fake_exe, cfg)
    assert r07 is not None
    assert r07.category == "Tools & Installers"
    assert r07.subcategory == "Windows installers"

    # EXT-08: Incomplete download (.crdownload) -> Wait / no move
    dl_part = tmp_path / "report.pdf.crdownload"
    dl_part.write_bytes(b"partial")
    res08, act08, _ = inspect_file_route(dl_part, cfg)
    assert res08 is None and act08 == "wait"


def test_ext09_to_ext19_groups_protections_disabled_categories_and_undo(tmp_path: Path) -> None:
    cfg = DropSortConfig(browser_link_hours=0, watch_dir=str(tmp_path), stability_wait_seconds=0, use_ocr_fallback=False)
    store = HistoryStore(db_path=tmp_path / "grp.db")
    org = Organizer(cfg, store)

    # EXT-09: Split archive (.7z.001 + .7z.002) moves together in one batch
    p1 = tmp_path / "archive.7z.001"
    p2 = tmp_path / "archive.7z.002"
    p1.write_bytes(b"part1")
    p2.write_bytes(b"part2")

    # EXT-11: Photo sidecar (.nef + .xmp) moves together into Images/Camera RAW images
    nef = tmp_path / "photo.nef"
    xmp = tmp_path / "photo.xmp"
    nef.write_bytes(b"nefraw")
    xmp.write_text("<xmp/>", encoding="utf-8")

    # EXT-12: Active project (.git repo) protected from recursive moves
    repo_src = tmp_path / "myrepo"
    (repo_src / ".git").mkdir(parents=True)
    (repo_src / "src").mkdir()
    proj_py = repo_src / "src" / "main.py"
    proj_py.write_text("print(1)\n", encoding="utf-8")
    assert evaluate_protection(proj_py) is not None

    # EXT-16: macOS .app bundle boundary protected
    bundle = tmp_path / "Sample.app" / "Contents"
    bundle.mkdir(parents=True)
    app_exe = bundle / "MacOS"
    app_exe.mkdir()
    inner = app_exe / "Sample"
    inner.write_bytes(b"bin")
    assert evaluate_protection(inner) is not None

    # EXT-14: Disabled professional category (model.stl, CAT-019 disabled)
    stl = tmp_path / "model.stl"
    stl.write_bytes(b"solid cube\nendsolid cube\n")
    res14, act14, _ = inspect_file_route(stl, cfg)
    assert res14 is None and act14 == "review"

    # EXT-15: Content mismatch fake text .pdf -> Review, not PDFs
    fake_pdf = tmp_path / "invoice.pdf"
    fake_pdf.write_text("Actually plain text invoice, not a real PDF document.", encoding="utf-8")
    res15, act15, _ = inspect_file_route(fake_pdf, cfg)
    assert res15 is None and act15 == "review"

    # Execute batch for valid complete items (archive.7z.001/.002 + photo.nef/.xmp)
    records = org.organize_all()
    moved_names = {r.filename for r in records}
    assert moved_names == {"archive.7z.001", "archive.7z.002", "photo.nef", "photo.xmp"}
    assert (tmp_path / "Archives" / "Split archives" / "archive.7z.001").exists()
    assert (tmp_path / "Archives" / "Split archives" / "archive.7z.002").exists()
    assert (tmp_path / "Images" / "Camera RAW images" / "photo.nef").exists()
    assert (tmp_path / "Images" / "Camera RAW images" / "photo.xmp").exists()
    assert stl.exists() and fake_pdf.exists()

    # EXT-19: Unused enabled category (Fonts) never creates an empty folder
    assert not (tmp_path / "Fonts").exists()
    assert not (tmp_path / "3D Models & Printing").exists()

    # EXT-18: Single Undo batch restores every group member atomically
    restored, failed, _ = org.undo_batch(records[0].batch_id)
    assert restored == 4 and failed == 0
    assert p1.exists() and p2.exists() and nef.exists() and xmp.exists()

    # EXT-10 & EXT-24 & EXT-17: GIS group & active DB sidecars
    # Incomplete GIS shapefile (EXT-24) -> held in Review even with CAT-020 enabled
    p1.unlink(); p2.unlink(); nef.unlink(); xmp.unlink(); stl.unlink(); fake_pdf.unlink()
    cfg.set_category_enabled("CAT-020", True)
    cfg.set_category_enabled("CAT-016", True)

    shp_only = tmp_path / "partial_map.shp"
    shp_only.write_bytes(b"shp")
    plans_inc = org.scan_plans()
    assert all(p.source_path != shp_only for p in plans_inc)
    assert any(it.source_path == shp_only and it.action == "review" for it in org.last_review_items)
    shp_only.unlink()

    # Complete GIS group (EXT-10) -> moves all 4 components together
    for ext in (".shp", ".shx", ".dbf", ".prj"):
        (tmp_path / f"map{ext}").write_bytes(b"gis")

    # Active SQLite DB + WAL/SHM (EXT-17) -> entire group protected
    db_main = tmp_path / "app.sqlite"
    db_main.write_bytes(b"SQLite format 3\x00")
    (tmp_path / "app.sqlite-wal").write_bytes(b"wal")
    (tmp_path / "app.sqlite-shm").write_bytes(b"shm")

    records2 = org.organize_all()
    assert {r.filename for r in records2} == {"map.shp", "map.shx", "map.dbf", "map.prj"}
    for ext in (".shp", ".shx", ".dbf", ".prj"):
        assert (tmp_path / "GIS & Mapping" / "Shapefiles" / f"map{ext}").exists()
    assert db_main.exists() and (tmp_path / "app.sqlite-wal").exists() and (tmp_path / "app.sqlite-shm").exists()

    # EXT-13: Changing config mapping affects future operations only (already sorted file stays)
    assert cfg.add_custom_extension(".examplefuture", "Documents", "Notes")[0]
    assert (tmp_path / "GIS & Mapping" / "Shapefiles" / "map.shp").exists()
    store.close()


def test_ext20_to_ext28_custom_protected_tax_patterns_and_compound_pro(tmp_path: Path) -> None:
    cfg = DropSortConfig(watch_dir=str(tmp_path), stability_wait_seconds=0, use_ocr_fallback=False)

    # EXT-20: Custom extension validated & routed without code changes
    ok, _ = cfg.add_custom_extension(".exampleformat", "Documents", "Notes")
    assert ok
    cust = tmp_path / "note.exampleformat"
    cust.write_text("custom", encoding="utf-8")
    r20 = classify_file(cust, cfg)
    assert r20 is not None and r20.relative_folder == Path("Documents") / "Notes"

    # EXT-21: Protected ambiguous key (.key) always protected by default
    priv_key = tmp_path / "private.key"
    priv_key.write_text("-----BEGIN PRIVATE KEY-----", encoding="utf-8")
    res21, act21, _ = inspect_file_route(priv_key, cfg)
    assert res21 is None and act21 == "protect"

    # EXT-22: Real PDF content routing vs unreadable corrupt PDF fallback
    good_pdf = tmp_path / "bill.pdf"
    _make_pdf(good_pdf, "Invoice #99 Payment Due")
    assert classify_file(good_pdf, cfg).subcategory == "Invoices & Receipts"
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"%PDF-broken")
    assert classify_file(bad_pdf, cfg).subcategory == "General"

    # EXT-23: Screenshot detector override vs regular photo
    shot = tmp_path / "Screenshot_20261215.png"
    shot.write_bytes(b"img")
    fam = tmp_path / "family.png"
    fam.write_bytes(b"img")
    assert classify_file(shot, cfg).category == "Screenshots"
    r23 = classify_file(fam, cfg)
    assert r23 is not None and r23.relative_folder == Path("Images") / "Common images"

    # EXT-25: Compound specialist extensions (.nii.gz, .osm.pbf) respect Professional gating
    nii = tmp_path / "scan.nii.gz"
    osm = tmp_path / "map.osm.pbf"
    nii.write_bytes(b"nii")
    osm.write_bytes(b"pbf")
    assert inspect_file_route(nii, cfg)[1] == "disabled_category"
    assert inspect_file_route(osm, cfg)[1] == "disabled_category"

    cfg.set_category_enabled("CAT-022", True)
    cfg.set_category_enabled("CAT-020", True)
    assert classify_file(nii, cfg).relative_folder == Path("Scientific & Research") / "Medical imaging"
    assert classify_file(osm, cfg).relative_folder == Path("GIS & Mapping") / "OpenStreetMap"

    # EXT-26: Protected metadata & secrets run BEFORE extension classification
    ini = tmp_path / "desktop.ini"
    env_prod = tmp_path / ".env.production"
    ini.write_text("[.ShellClassInfo]", encoding="utf-8")
    env_prod.write_text("SECRET=123", encoding="utf-8")
    assert inspect_file_route(ini, cfg)[1] == "skip"
    assert inspect_file_route(env_prod, cfg)[1] == "protect"

    # EXT-27: Tax-year extension pattern PAT-003 (^.tax[0-9]{4}$)
    tax = tmp_path / "return.tax2027"
    tax.write_bytes(b"taxdata")
    assert inspect_file_route(tax, cfg)[1] == "disabled_category"
    cfg.set_category_enabled("CAT-017", True)
    r27 = classify_file(tax, cfg)
    assert r27 is not None and r27.relative_folder == Path("Finance & Accounting") / "Tax software"

    # EXT-28: Rare proprietary suffix with blank MIME works cleanly without fabricated MIME
    reg = get_extension_registry()
    pwmo_spec = reg.extensions_by_suffix[".pwmo"]
    assert pwmo_spec.mime == ""
    cfg.set_category_enabled("CAT-019", True)
    pwmo = tmp_path / "print_job.pwmo"
    pwmo.write_bytes(b"photon")
    r28 = classify_file(pwmo, cfg)
    assert r28 is not None and r28.relative_folder == Path("3D Models & Printing") / "3D printing"

    # Flat mode toggle test (nested_category_folders=False)
    cfg_flat = DropSortConfig(watch_dir=str(tmp_path), nested_category_folders=False)
    r_flat = preview_filename_route("quarterly.xlsx", cfg_flat)
    assert r_flat is not None and r_flat.relative_folder == Path("Documents") and r_flat.subcategory is None


def test_settings_ui_extension_database_and_nested_toggle(tmp_path: Path) -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from dropsort.ui.main_window import DropSortMainWindow

    dl = tmp_path / "Downloads"
    dl.mkdir()
    cfg = DropSortConfig(
        watch_dirs=[str(dl)],
        onboarding_completed=True,
        auto_watch=False,
        start_at_login=False,
        stability_wait_seconds=0,
    )
    store = HistoryStore(tmp_path / "ui_reg.db")
    app = QApplication.instance() or QApplication([])
    with patch.object(DropSortConfig, "config_path", return_value=tmp_path / "reg_cfg.json"):
        win = DropSortMainWindow(cfg, store, skip_splash=True)
        assert win.sw_nested_category_folders.isChecked()
        assert not win.sw_pro_categories.isChecked()

        # Enable Professional categories from UI toggle
        win.sw_pro_categories.setChecked(True)
        win.sw_pro_categories.toggled.emit(True)
        assert cfg.is_category_enabled("CAT-017")
        assert cfg.is_category_enabled("CAT-020")

        # Add valid custom extension from UI
        win.custom_ext_input.setText(".mycustomfmt")
        win._add_custom_extension_rule()
        assert ".mycustomfmt" in cfg.custom_extensions

        # Live filename tester reports protected credentials cleanly
        win.rule_test_filename_input.setText(".env.production")
        assert "Protect" in win.pdf_test_label.text()

        win._quitting = True
        win.close()
        app.processEvents()
