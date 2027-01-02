import inspect

import pytest

from familiar import drivers, engines, interfaces, sim


def classes(module):
    return [
        kind
        for _, kind in inspect.getmembers(module, inspect.isclass)
        if kind.__module__ == module.__name__
    ]


INTERFACES = [
    kind
    for kind in classes(interfaces)
    if inspect.isabstract(kind) and kind is not interfaces.Service
]
# The speech engines have real drivers, in engines.py.
SPEECH = [interfaces.SpeechToText, interfaces.TextToSpeech]
NOT_BUILT = [kind for kind in INTERFACES if kind not in SPEECH]


def test_the_interfaces_are_found():
    assert len(INTERFACES) == 9


@pytest.mark.parametrize("interface", INTERFACES)
def test_every_interface_has_one_simulator(interface):
    found = [kind for kind in classes(sim) if issubclass(kind, interface)]
    assert len(found) == 1
    found[0]()  # Fails if a method is missing.


@pytest.mark.parametrize("interface", SPEECH)
def test_every_speech_engine_has_one_driver(interface):
    found = [kind for kind in classes(engines) if issubclass(kind, interface)]
    assert len(found) == 1
    assert not inspect.isabstract(found[0])


@pytest.mark.parametrize("interface", NOT_BUILT)
def test_every_other_interface_has_one_driver_stub(interface):
    found = [kind for kind in classes(drivers) if issubclass(kind, interface)]
    assert len(found) == 1
    found[0]()


@pytest.mark.parametrize("interface", NOT_BUILT)
def test_the_driver_stubs_say_they_are_not_built(interface):
    driver = next(k for k in classes(drivers) if issubclass(k, interface))()
    for name in interface.__abstractmethods__:
        member = inspect.getattr_static(driver, name)
        with pytest.raises(NotImplementedError, match="not built yet"):
            if isinstance(member, property):
                getattr(driver, name)
            else:
                arguments = {
                    parameter.name: None
                    for parameter in inspect.signature(member).parameters.values()
                    if parameter.name != "self"
                }
                getattr(driver, name)(**arguments)
