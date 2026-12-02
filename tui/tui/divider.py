"""The line between the findings list and a finding's detail, which the person drags to give either more rows. Asked
by the owner: a long detail needed more room to read, a long list more to scan."""

from __future__ import annotations

from textual import events
from textual.css.scalar import Scalar
from textual.widget import Widget
from textual.widgets import DataTable

#: The rows the list keeps, its header among them, and the rows the detail keeps: their styles' least heights.
LIST_ROWS_MIN = 4
DETAIL_ROWS_MIN = 3


class Divider(Widget):
    """One row between `above`, the findings table, and `below`, the detail. A drag moves it with the mouse, and a move
    with no button held ends the drag: a terminal tells no release outside its window."""

    ALLOW_SELECT = False  # a drag moves the divider, never selects the text around it
    FOCUS_ON_CLICK = False  # the table keeps the focus

    def __init__(self, above: str, below: str, *, id: str) -> None:
        super().__init__(id=id)
        self._above, self._below = above, below
        # Where a drag started: the mouse's row, the list's rows and its share.
        self._grab: tuple[float, int, Scalar | None] | None = None

    def render(self) -> str:
        return ""  # a line alone, no words on it

    def set_rows(self, rows: int) -> None:
        """The list `rows` high, as near as each one's least allows, and the rest the detail's. Each is given its rows
        as whole shares, so each keeps its part as the screen resizes. Measured: a share such as 2.357fr lost a row, as
        Textual places a widget at the whole row below its fraction. The chosen finding stays in view."""
        table, below = self._table(), self.screen.query_one(self._below)
        room = table.outer_size.height + below.outer_size.height
        if room < LIST_ROWS_MIN + DETAIL_ROWS_MIN:
            return
        rows = min(max(rows, LIST_ROWS_MIN), room - DETAIL_ROWS_MIN)
        before = table.styles.height
        table.styles.height = f"{rows}fr"
        if table.styles.height == before:  # nothing moved: the list stays where the person scrolled it
            return
        below.styles.height = f"{room - rows}fr"
        if table.row_count:
            table.call_after_refresh(table.move_cursor, row=table.cursor_row)

    def _table(self) -> DataTable:
        return self.screen.query_one(self._above, DataTable)

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button == 1:
            table = self._table()
            self._grab = (event.screen_y, table.outer_size.height, table.styles.height)
            self.capture_mouse()
            event.stop()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._grab is None:
            return
        if not event.button:
            self._end()
            return
        started, rows, _ = self._grab
        self.set_rows(rows + round(event.screen_y - started))

    def on_mouse_up(self) -> None:
        if self._grab is not None:
            self._end()

    def on_mouse_release(self) -> None:  # the capture ended elsewhere
        self._grab = None

    def _end(self) -> None:
        grab, self._grab = self._grab, None
        self.release_mouse()
        table = self._table()
        # A drag that moved the line: the last height is laid out by now, and a fast drag scrolled for an old one.
        if grab and table.styles.height != grab[2] and table.row_count:
            table.call_after_refresh(table.move_cursor, row=table.cursor_row)
