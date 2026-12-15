import json

from app import export_openapi


def test_schema_lists_health_without_a_server():
    schema = export_openapi.build_schema()
    assert schema["info"]["title"] == "AskDesk API"
    assert "get" in schema["paths"]["/health"]


def test_main_writes_the_schema_file(tmp_path, capsys):
    out = tmp_path / "openapi.json"
    assert export_openapi.main(["--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == export_openapi.build_schema()
    assert "Wrote" in capsys.readouterr().out


def test_schema_does_not_contain_settings_values():
    text = export_openapi.render(export_openapi.build_schema())
    assert "schema-export-placeholder" not in text
    assert "postgresql" not in text


def test_committed_openapi_json_is_up_to_date():
    committed = export_openapi.DEFAULT_OUT
    assert committed.exists(), "run: python -m app.export_openapi"
    assert committed.read_text(encoding="utf-8") == export_openapi.render(
        export_openapi.build_schema()
    ), "openapi.json is out of date: run python -m app.export_openapi and commit it"
