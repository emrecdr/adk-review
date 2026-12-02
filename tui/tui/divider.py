"""The line between the findings list and a finding's detail, which the person drags to give either more rows. Asked
by the owner: a long detail needed more room to read, a long list more to scan."""

from __future__ import annotations

from textual import events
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
        # Where a drag started: the mouse's row and the list's rows; the rows it last asked for, and whether it moved.
        self._grab: tuple[float, int, int, bool] | None = None

    def render(self) -> str:
        return ""  # a line alone, no words on it

    def set_rows(self, rows: int) -> bool:
        """The list `rows` high, as near as each one's least allows, and the rest the detail's. Each is given its rows
        as whole shares, so each keeps its part as the screen resizes. Measured: a share such as 2.357fr lost a row, as
        Textual places a widget at the whole row below its fraction. Where the list's rows change, the chosen finding
        stays in view, and it says whether they did."""
        table, below = self._table(), self.screen.query_one(self._below)
        room = table.outer_size.height + below.outer_size.height
        if room < LIST_ROWS_MIN + DETAIL_ROWS_MIN:
            return False
        rows = min(max(rows, LIST_ROWS_MIN), room - DETAIL_ROWS_MIN)
        table.styles.height = f"{rows}fr"
        below.styles.height = f"{room - rows}fr"
        if rows == table.outer_size.height:  # past the least or the most: the list stays where it was scrolled
            return False
        if table.row_count:
            table.call_after_refresh(table.move_cursor, row=table.cursor_row)
        return True

    def _table(self) -> DataTable:
        return self.screen.query_one(self._above, DataTable)

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button == 1:
            rows = self._table().outer_size.height
            self._grab = (event.screen_y, rows, rows, False)
            self.capture_mouse()
            event.stop()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._grab is None:
            return
        if not event.button:
            self._end()
            return
        started, rows, asked, moved = self._grab
        wanted = rows + round(event.screen_y - started)
        if wanted != asked:  # a click, or a move along the line, asks nothing: the list stays where it was scrolled
            self._grab = (started, rows, wanted, self.set_rows(wanted) or moved)

    def on_mouse_up(self) -> None:
        if self._grab is not None:
            self._end()

    def on_mouse_release(self) -> None:  # the capture ended, here or another way: a drag still held ends as one
        if self._grab is not None:
            self._end()

    def _end(self) -> None:
        grab, self._grab = self._grab, None
        self.release_mouse()
        table = self._table()
        # A drag that moved the line, back to its start too: the last height is laid out by now, and the moves
        # scrolled for heights before it.
        if grab and grab[3] and table.row_count:
            table.call_after_refresh(table.move_cursor, row=table.cursor_row)
