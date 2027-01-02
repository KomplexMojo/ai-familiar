import inspect

import pytest

from familiar import chat, drivers, hearing, interfaces, sim, sound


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
# These have real drivers, in chat.py, hearing.py and sound.py.
BUILT = (
    interfaces.LanguageModel,
    interfaces.SpeechDetector,
    interfaces.Microphone,
    interfaces.Speaker,
)
NOT_BUILT = [kind for kind in INTERFACES if kind not in BUILT]


def test_the_interfaces_are_found():
    assert len(INTERFACES) == 9


@pytest.mark.parametrize("interface", INTERFACES)
def test_every_interface_has_one_simulator(interface):
    found = [kind for kind in classes(sim) if issubclass(kind, interface)]
    assert len(found) == 1
    found[0]()  # Fails if a method is missing.


def test_the_ai_models_have_drivers():
    for driver in (chat.HomeModel, chat.FreeOpenRouterModel):
        assert issubclass(driver, interfaces.LanguageModel)
        assert not inspect.isabstract(driver)


def test_the_microphone_and_the_speaker_have_drivers():
    assert isinstance(sound.AlsaMicrophone(), interfaces.Microphone)
    assert isinstance(sound.AlsaSpeaker(), interfaces.Speaker)


def test_the_speech_detector_has_a_driver():
    assert issubclass(hearing.LocalSpeechDetector, interfaces.SpeechDetector)
    assert not inspect.isabstract(hearing.LocalSpeechDetector)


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
