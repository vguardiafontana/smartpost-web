from pathlib import Path


def test_setup_reuses_denuncias_profile_and_does_not_touch_personal_profile(tmp_path, monkeypatch):
    from app.denuncias import chrome_profile
    chrome = tmp_path / 'Google' / 'Chrome' / 'Application' / 'chrome.exe'
    chrome.parent.mkdir(parents=True)
    chrome.touch()
    monkeypatch.setenv('PROGRAMFILES', str(tmp_path))
    monkeypatch.delenv('PROGRAMFILES(X86)', raising=False)
    monkeypatch.delenv('LOCALAPPDATA', raising=False)
    monkeypatch.setattr(chrome_profile.shutil, 'which', lambda _: None)
    monkeypatch.setattr(chrome_profile, 'resolve_path', lambda cfg, key: tmp_path / 'smartpost' / 'denuncias')
    calls = []
    monkeypatch.setattr(chrome_profile.subprocess, 'Popen', lambda args: calls.append(args))
    chrome_profile.open_chrome_setup({})
    expected = chrome_profile.chrome_profile_path({})
    assert expected == tmp_path / 'smartpost' / 'denuncias_chrome'
    assert calls == [[str(chrome), f'--user-data-dir={expected}', '--new-window', 'https://accounts.google.com/']]
    assert expected.is_dir()


def test_open_personal_brave_keeps_existing_profile(tmp_path, monkeypatch):
    from app.denuncias import chrome_profile
    brave = tmp_path / 'BraveSoftware' / 'Brave-Browser' / 'Application' / 'brave.exe'
    brave.parent.mkdir(parents=True)
    brave.touch()
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.delenv('PROGRAMFILES', raising=False)
    monkeypatch.delenv('PROGRAMFILES(X86)', raising=False)
    monkeypatch.setattr(chrome_profile.shutil, 'which', lambda _: None)
    calls = []
    monkeypatch.setattr(chrome_profile.subprocess, 'Popen', lambda args: calls.append(args))
    chrome_profile.open_personal_brave('https://seguridad.gba.gob.ar/#/robo-otros')
    assert calls == [[str(brave), 'https://seguridad.gba.gob.ar/#/robo-otros']]
