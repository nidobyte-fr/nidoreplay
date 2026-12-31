import sys

import pytest

import start


def test_python_trop_ancien(monkeypatch):
    monkeypatch.setattr(sys, "version_info", (3, 9, 0))
    with pytest.raises(SystemExit, match="Python 3.11 ou plus récent est nécessaire"):
        start.main()
