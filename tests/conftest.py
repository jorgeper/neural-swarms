import pytest

from neural_swarms import providers


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: takes seconds and comes late. In a parallel run it begins first, not alone at the end")
    config.addinivalue_line("markers", "xdist_group(name): of pytest-xdist, which may not be there")
    if getattr(config.option, "dist", None) == "load":  # what -n of pytest-xdist means: it hands out the tests in chunks
        config.option.dist = "loadgroup"  # one at a time, and a group (pytest.mark.xdist_group) to one worker


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    if hasattr(config, "workerinput"):  # in a worker of pytest-xdist
        items.sort(key=lambda item: item.get_closest_marker("slow") is None)


@pytest.fixture(autouse=True)
def providers_file(tmp_path_factory, monkeypatch):
    """Never the real one. Every provider is configured (with no keys to inject)."""
    path = tmp_path_factory.mktemp("providers") / "providers.json"
    monkeypatch.setattr(providers, "FILE", path)
    monkeypatch.setattr(providers, "configured", lambda name, saved, real=providers.configured:
                        real(name, saved) if path.exists() else True)
    return path


@pytest.fixture(autouse=True)
def no_sandbox_setting(monkeypatch):
    """Not that of whoever runs the tests. A test that is about the setting sets it itself."""
    monkeypatch.delenv("NEURAL_SWARMS_SANDBOX", raising=False)
