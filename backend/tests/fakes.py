"""Fake chat models for tests: scripted replies, no network."""
from langchain_core.language_models.fake_chat_models import FakeListChatModel


def fake_chat(*responses: str) -> FakeListChatModel:
    return FakeListChatModel(responses=list(responses))
