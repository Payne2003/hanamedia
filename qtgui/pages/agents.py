from ..base import Page, scroll_page
from ..widgets import label


class AgentsPage(Page):
    key = "agents"
    title = "Không gian Agent"

    def __init__(self, window):
        super().__init__(window)
        lay = scroll_page(self)
        lay.addWidget(label("Không gian Agent", "h1"))
        lay.addWidget(label("Đang port.", "muted"))
