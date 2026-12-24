"""The chat part: conversation flow, customer web chat, test hooks, reminders and STOP."""


def build(ctx):
    from chat.service import ChatService

    return ChatService(ctx)
