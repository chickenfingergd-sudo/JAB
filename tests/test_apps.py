from pathlib import Path

from jab import apps

ENTRIES = {
    "brave-browser.desktop": "Name=Brave Web Browser\nGenericName=Web Browser\nExec=/usr/bin/brave %U\n",
    "org.gnome.Nautilus.desktop": "Name=Files\nGenericName=File Manager\nExec=nautilus --new-window %U\n",
    "steam.desktop": "Name=Steam\nExec=/usr/bin/steam %U\n",
    "btop.desktop": "Name=btop++\nExec=btop\nTerminal=true\n",
    "gone.desktop": "Name=Gone\nExec=gone\nHidden=true\n",
    "link.desktop": "Name=Link\nType=Link\nURL=https://example.com\n",
}


def make_apps(tmp_path: Path):
    d = tmp_path / "applications"
    d.mkdir()
    for name, body in ENTRIES.items():
        if "Type=" not in body:
            body += "Type=Application\n"
        (d / name).write_text("[Desktop Entry]\n" + body)
    return apps.load_apps([d])


def test_loads_only_visible_applications(tmp_path):
    ids = {a.id for a in make_apps(tmp_path)}
    assert ids == {"brave-browser.desktop", "org.gnome.Nautilus.desktop", "steam.desktop", "btop.desktop"}


def test_field_codes_removed(tmp_path):
    brave = apps.find_app("brave", make_apps(tmp_path))
    assert brave.command() == ["/usr/bin/brave"]
    assert brave.binary == "brave"


def test_matching(tmp_path):
    lst = make_apps(tmp_path)
    assert apps.find_app("brave", lst).id == "brave-browser.desktop"
    assert apps.find_app("Brave browser", lst).id == "brave-browser.desktop"
    assert apps.find_app("file manager", lst).name == "Files"
    assert apps.find_app("steam", lst).name == "Steam"
    assert apps.find_app("discord", lst) is None


def test_aliases(tmp_path):
    lst = make_apps(tmp_path)
    assert apps.find_app("games", lst, {"games": "steam"}).name == "Steam"


def test_env_file(tmp_path, monkeypatch):
    from jab import config

    env = tmp_path / "env"
    env.write_text("# comment\nNVIDIA_API_KEY=nvapi-abc\nANTHROPIC_API_KEY=\nexport OTHER_X='q'\n")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.delenv("OTHER_X", raising=False)
    config.load_env_file(env)
    import os
    assert os.environ["NVIDIA_API_KEY"] == "nvapi-abc"
    assert os.environ["ANTHROPIC_API_KEY"] == ""
    assert os.environ["OTHER_X"] == "q"
