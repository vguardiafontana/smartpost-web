import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

from app.gui.busqueda_guias_page import ChatWindow


def test_open_two_chats_without_sending_and_keep_browser_open(monkeypatch):
    import app.core.config as config
    import app.delivery.gateway as gateway
    import app.delivery.whatsapp as whatsapp

    visited = []
    state = {'closed': False, 'context_exited': False}

    class Page:
        def is_closed(self):
            return state['closed']

        async def goto(self, url, **kwargs):
            visited.append(url)

    @asynccontextmanager
    async def session(cfg, visible):
        assert visible is True
        yield SimpleNamespace(pages=[Page()])
        state['context_exited'] = True

    async def logged_in(page):
        pass

    monkeypatch.setattr(config, 'load_config', lambda: {})
    monkeypatch.setattr(gateway, 'profile_session', session)
    monkeypatch.setattr(whatsapp, 'wait_until_logged_in', logged_in)

    async def run():
        window = ChatWindow()
        window.pending.put('+5491123456789')
        window.pending.put('+5491134567890')
        task = asyncio.create_task(window._browse())
        await asyncio.sleep(0.05)
        assert not task.done()
        assert not state['context_exited']
        assert visited == [
            'https://web.whatsapp.com/send?phone=5491123456789',
            'https://web.whatsapp.com/send?phone=5491134567890',
        ]
        state['closed'] = True
        await task
        assert state['context_exited']

    asyncio.run(run())
