import pytest

import launch


def test_rejects_raw_escape(tmp_path):
    cooked = tmp_path / "cooked"
    cooked.mkdir()
    (cooked / "alias").symlink_to(tmp_path, target_is_directory=True)
    for name in ("../raw/body.glb", "alias/body.glb", "C:/body.glb", "https://example.invalid"):
        with pytest.raises(ValueError):
            launch.inside(cooked, name)
