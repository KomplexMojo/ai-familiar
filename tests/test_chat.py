import base64

import pytest
from fake_ai import KEY, FakeAI, says

from familiar import chat
from familiar.chat import FreeOpenRouterModel, HomeModel
from familiar.interfaces import Message, Refused, Unavailable
from familiar.protocol import Computer

QUESTION = [Message("system", "Be brief."), Message("user", "What is this?")]
PHOTO = b"\xff\xd8 pretend \xff\xd9"
FREE = "maker/model:free"


@pytest.fixture
def server():
    with FakeAI() as fake:
        yield fake


@pytest.fixture
def home(server):
    return HomeModel(Computer(server.url, KEY), "small:3b")


@pytest.fixture
def openrouter(server, monkeypatch):
    monkeypatch.setattr(chat, "OPENROUTER_URL", server.url)
    return FreeOpenRouterModel(KEY, FREE)


def test_a_question_is_sent_in_the_shared_format(server, home):
    assert home.answer(QUESTION, timeout=3) == "Nevermore."
    [(path, headers, body)] = server.requests
    assert path == "/v1/chat/completions"
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert headers["Content-Type"] == "application/json"
    assert body == {
        "model": "small:3b",
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "What is this?"},
        ],
        "stream": False,
        "max_tokens": 150,
    }


def test_a_long_model_list_and_hidden_reasoning_are_no_problem(server, home):
    server.models = [{"id": f"model-{number}"} for number in range(5000)]
    home.check()
    server.reply["choices"][0]["message"]["reasoning"] = "Hmm. " * 20_000
    assert home.answer(QUESTION, timeout=3) == "Nevermore."


def test_a_photo_goes_with_the_last_message(server, home):
    home.answer(QUESTION, timeout=3, photo=PHOTO)
    first, last = server.requests[0][2]["messages"]
    assert first["content"] == "Be brief."
    text, image = last["content"]
    assert text == {"type": "text", "text": "What is this?"}
    kind, data = image["image_url"]["url"].split(",")
    assert kind == "data:image/jpeg;base64"
    assert base64.b64decode(data) == PHOTO


@pytest.mark.parametrize("status", [402, 404, 429, 500])
def test_limits_and_errors_are_unavailable(server, openrouter, status):
    server.status = status
    with pytest.raises(Unavailable):
        openrouter.answer(QUESTION, timeout=3)


def test_a_wrong_key_is_refused(server, home):
    server.status = 401
    with pytest.raises(Refused):
        home.answer(QUESTION, timeout=3)


@pytest.mark.parametrize(
    "reply",
    [
        {"error": {"code": 502, "message": "failed after it started"}},
        {"choices": []},
        {"choices": [None]},
        {"choices": [{"message": None}]},
        says(None),
        says("  "),
        says("Half an ans", finish_reason="error"),
    ],
)
def test_an_answer_without_text_is_unavailable(server, home, reply):
    server.reply = reply
    with pytest.raises(Unavailable):
        home.answer(QUESTION, timeout=3)


@pytest.mark.parametrize(
    "name",
    [
        "maker/model",
        "maker/model:freedom",
        "maker/model:free:online",
        "maker/model:online:free",
        "maker/model:free,maker/model",
        "maker/model:free\n",
        "maker/model:FREE",
        "openrouter/auto",
        ":free",
        "",
    ],
)
def test_a_paid_model_is_refused(name):
    with pytest.raises(ValueError, match="not a free"):
        FreeOpenRouterModel(KEY, name)


def test_openrouter_is_told_to_charge_nothing(server, openrouter):
    openrouter.answer(QUESTION, timeout=3)
    body = server.requests[0][2]
    assert body["model"] == FREE
    assert "models" not in body  # OpenRouter's own fallback list
    assert body["provider"]["max_price"] == {
        "prompt": 0,
        "completion": 0,
        "request": 0,
        "image": 0,
    }


@pytest.mark.parametrize(
    "host", ["openrouter.ai", "OpenRouter.ai", "www.openrouter.ai", "openrouter.ai."]
)
def test_openrouter_cannot_pass_as_a_home_computer(host):
    with pytest.raises(ValueError):
        HomeModel(Computer(f"https://{host}/api/v1", KEY), "maker/model")


def test_checking_openrouter_sends_nothing(server, openrouter):
    openrouter.check()
    assert server.requests == []


def test_a_server_that_is_gone_is_unavailable(monkeypatch):
    with FakeAI() as gone:
        pass
    monkeypatch.setattr(chat, "OPENROUTER_URL", gone.url)
    for model in (
        HomeModel(Computer(gone.url, KEY), "m"),
        FreeOpenRouterModel(KEY, FREE),
    ):
        with pytest.raises(Unavailable):
            model.check()
        with pytest.raises(Unavailable):
            model.answer(QUESTION, timeout=3)
