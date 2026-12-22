from app.export_data_map import OUT, render


def test_the_written_data_map_matches_the_app():
    """If this fails, run: python -m app.export_data_map"""
    assert OUT.read_text(encoding="utf-8") == render()
