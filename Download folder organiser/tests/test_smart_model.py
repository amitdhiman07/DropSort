"""Daily vs smart local models for Sunny."""

from __future__ import annotations

from dropsort.agent.llm_nlu import needs_smart_answer
from dropsort.ai_sorter import is_vision_model_name
from dropsort.config import DropSortConfig


def test_smart_routing_phrases() -> None:
    assert needs_smart_answer("explain this python traceback")
    assert needs_smart_answer("solve the equation 3x + 2 = 11")
    assert needs_smart_answer("write a short project update for the team")
    assert needs_smart_answer("why is the sky blue and how does scattering work in the atmosphere")
    assert not needs_smart_answer("how are you")
    assert not needs_smart_answer("thanks")


def test_model_helpers_fall_back() -> None:
    cfg = DropSortConfig(ollama_model="gemma4:12b", ollama_smart_model="")
    assert cfg.daily_ollama_model() == "gemma4:12b"
    assert cfg.mid_ollama_model() == ""
    assert cfg.smart_ollama_model() == "gemma4:12b"
    cfg.ollama_mid_model = "gpt-oss:20b"
    cfg.ollama_smart_model = "qwen3.8:27b"
    assert cfg.mid_ollama_model() == "gpt-oss:20b"
    assert cfg.smart_ollama_model() == "qwen3.8:27b"


def test_record_text_reads_scanned_image(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from dropsort.agent.tools_files import record_text

    img = tmp_path / "scan.png"
    img.write_bytes(b"not-a-real-image")
    rec = SimpleNamespace(id=1, dest_path=str(img))
    host = SimpleNamespace(
        store=SimpleNamespace(get_content_text=lambda _id: ""),
        config=SimpleNamespace(use_ocr_fallback=True, ocr_languages="eng"),
    )
    monkeypatch.setattr(
        "dropsort.pdf_analyzer.extract_image_text_with_ocr",
        lambda path, max_chars=3500: "Invoice total 1200",
    )
    assert "1200" in record_text(host, rec)


def test_choose_model_follows_free_ram(monkeypatch) -> None:
    from dropsort.agent import model_pick

    cfg = DropSortConfig(
        ollama_model="gemma4:12b",
        ollama_mid_model="gpt-oss:20b",
        ollama_smart_model="qwen3.8:27b",
        ollama_url="http://localhost:11434",
    )
    monkeypatch.setattr(
        model_pick,
        "installed_model_sizes",
        lambda _url: {
            "gemma4:12b": 7.2,
            "gemma4": 7.2,
            "gpt-oss:20b": 13.1,
            "gpt-oss": 13.1,
            "qwen3.8:27b": 18.1,
            "qwen3.8": 18.1,
            "llama3.2:1b": 1.2,
        },
    )
    monkeypatch.setattr(model_pick, "loaded_ollama_gb", lambda _url: 0.0)

    monkeypatch.setattr(model_pick, "available_ram_gb", lambda: 20.0)
    assert model_pick.choose_answer_model(cfg, prefer_smart=True) == "qwen3.8:27b"

    monkeypatch.setattr(model_pick, "available_ram_gb", lambda: 16.0)
    assert model_pick.choose_answer_model(cfg, prefer_smart=True) == "gpt-oss:20b"
    assert model_pick.choose_answer_model(cfg, prefer_smart=False) == "gemma4:12b"

    monkeypatch.setattr(model_pick, "available_ram_gb", lambda: 11.0)
    assert model_pick.choose_answer_model(cfg, prefer_smart=True) == "gemma4:12b"
    assert model_pick.choose_answer_model(cfg, prefer_smart=False) == "gemma4:12b"

    monkeypatch.setattr(model_pick, "available_ram_gb", lambda: 3.0)
    assert model_pick.choose_answer_model(cfg, prefer_smart=True) == "llama3.2:1b"


def test_gpt_oss_keeps_low_thinking() -> None:
    from dropsort.agent.model_pick import think_setting

    assert think_setting("gpt-oss:20b", True) == "medium"
    assert think_setting("gpt-oss:20b", False) == "low"
    assert think_setting("gemma4:12b", False) is False


def test_new_models_count_as_vision() -> None:
    assert is_vision_model_name("gemma4:12b")
    assert is_vision_model_name("qwen3.8:27b")
    assert not is_vision_model_name("qwen2.5:14b")
    assert not is_vision_model_name("gpt-oss:20b")
