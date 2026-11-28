"""The editor's document model and its undoable edit commands."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QUndoCommand, QUndoStack

from labelle.lib.document import Element, LabelDocument, element_from_dict

ElementState = dict[str, Any]

PAGE_FIELDS = ("width_mm", "height_mm", "auto_length", "end_margin_mm")


class EditorModel(QObject):
    """Owns the LabelDocument; every change goes through the undo stack."""

    #: Element properties or geometry changed (ids)
    elements_changed = pyqtSignal(list)
    #: Elements were added, removed or reordered
    structure_changed = pyqtSignal()
    #: Page size or settings changed
    page_changed = pyqtSignal()
    #: A different document was loaded
    document_replaced = pyqtSignal()

    def __init__(self, document: LabelDocument | None = None) -> None:
        super().__init__()
        self.document = document or LabelDocument()
        self.undo_stack = QUndoStack(self)

    # --- Queries ---

    def element(self, element_id: str) -> Element:
        element = self.document.find(element_id)
        if element is None:
            raise KeyError(element_id)
        return element

    def index_of(self, element_id: str) -> int:
        return next(
            i for i, e in enumerate(self.document.elements) if e.id == element_id
        )

    @property
    def ids(self) -> list[str]:
        return [e.id for e in self.document.elements]

    # --- Whole-document operations (not undoable) ---

    def replace_document(self, document: LabelDocument) -> None:
        self.document = document
        self.undo_stack.clear()
        self.document_replaced.emit()

    # --- Undoable operations ---

    def add(self, elements: list[Element], text: str | None = None) -> None:
        if elements:
            self.undo_stack.push(AddElementsCommand(self, elements, text))

    def remove(self, ids: list[str]) -> None:
        ids = [i for i in ids if self.document.find(i) is not None]
        if ids:
            self.undo_stack.push(RemoveElementsCommand(self, ids))

    def change(
        self,
        updates: dict[str, ElementState],
        text: str = "Edit",
        merge_key: str | None = None,
    ) -> None:
        """Apply property updates: {element id: {field: new value}}."""
        changes = {}
        for element_id, values in updates.items():
            element = self.element(element_id)
            before = {k: getattr(element, k) for k in values}
            if before != values:
                changes[element_id] = (before, dict(values))
        if changes:
            self.undo_stack.push(ChangeElementsCommand(self, changes, text, merge_key))

    def reorder(self, new_ids: list[str], text: str = "Reorder") -> None:
        if new_ids != self.ids:
            self.undo_stack.push(ReorderCommand(self, self.ids, new_ids, text))

    def change_page(self, values: dict[str, Any], text: str = "Page settings") -> None:
        before = {k: getattr(self.document, k) for k in values}
        if before != values:
            self.undo_stack.push(PageCommand(self, before, dict(values), text))

    # --- Primitive mutations, used by the commands ---

    def _insert(self, elements: list[tuple[int, Element]]) -> None:
        for index, element in sorted(elements, key=lambda item: item[0]):
            self.document.elements.insert(index, element)
        self.structure_changed.emit()

    def _take(self, ids: list[str]) -> list[tuple[int, Element]]:
        taken = [(self.index_of(i), self.element(i)) for i in ids]
        self.document.elements = [e for e in self.document.elements if e.id not in ids]
        self.structure_changed.emit()
        return taken

    def _apply(self, states: dict[str, ElementState]) -> None:
        for element_id, values in states.items():
            element = self.element(element_id)
            for key, value in values.items():
                setattr(element, key, value)
            element._coerce()
        self.elements_changed.emit(list(states))

    def _set_order(self, ids: list[str]) -> None:
        by_id = {e.id: e for e in self.document.elements}
        self.document.elements = [by_id[i] for i in ids]
        self.structure_changed.emit()

    def _set_page(self, values: dict[str, Any]) -> None:
        for key, value in values.items():
            setattr(self.document, key, value)
        self.page_changed.emit()


class AddElementsCommand(QUndoCommand):
    def __init__(
        self, model: EditorModel, elements: list[Element], text: str | None = None
    ) -> None:
        name = elements[0].DISPLAY_NAME if len(elements) == 1 else "elements"
        super().__init__(text or f"Add {name}")
        self._model = model
        self._data = [e.to_dict() for e in elements]
        self._ids = [e.id for e in elements]
        start = len(model.document.elements)
        self._indices = list(range(start, start + len(elements)))

    def redo(self) -> None:
        elements = [element_from_dict(d) for d in self._data]
        self._model._insert(list(zip(self._indices, elements, strict=True)))

    def undo(self) -> None:
        self._model._take(self._ids)


class RemoveElementsCommand(QUndoCommand):
    def __init__(self, model: EditorModel, ids: list[str]) -> None:
        super().__init__("Delete" if len(ids) > 1 else "Delete element")
        self._model = model
        self._ids = ids
        self._taken: list[tuple[int, dict[str, Any]]] = []

    def redo(self) -> None:
        taken = self._model._take(self._ids)
        self._taken = [(index, element.to_dict()) for index, element in taken]

    def undo(self) -> None:
        self._model._insert(
            [(index, element_from_dict(data)) for index, data in self._taken]
        )


class ChangeElementsCommand(QUndoCommand):
    _MERGE_ID = 0x1ABE11E

    def __init__(
        self,
        model: EditorModel,
        changes: dict[str, tuple[ElementState, ElementState]],
        text: str,
        merge_key: str | None,
    ) -> None:
        super().__init__(text)
        self._model = model
        self._changes = changes
        self._merge_key = merge_key

    def id(self) -> int:
        return self._MERGE_ID if self._merge_key else -1

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, ChangeElementsCommand):
            return False
        if other._merge_key != self._merge_key or set(other._changes) != set(
            self._changes
        ):
            return False
        for element_id, (_, after) in other._changes.items():
            before, _ = self._changes[element_id]
            self._changes[element_id] = (before, after)
        return True

    def redo(self) -> None:
        self._model._apply({i: after for i, (_, after) in self._changes.items()})

    def undo(self) -> None:
        self._model._apply({i: before for i, (before, _) in self._changes.items()})


class ReorderCommand(QUndoCommand):
    def __init__(
        self, model: EditorModel, before: list[str], after: list[str], text: str
    ) -> None:
        super().__init__(text)
        self._model = model
        self._before = before
        self._after = after

    def redo(self) -> None:
        self._model._set_order(self._after)

    def undo(self) -> None:
        self._model._set_order(self._before)


class PageCommand(QUndoCommand):
    def __init__(
        self,
        model: EditorModel,
        before: dict[str, Any],
        after: dict[str, Any],
        text: str,
    ) -> None:
        super().__init__(text)
        self._model = model
        self._before = before
        self._after = after

    def redo(self) -> None:
        self._model._set_page(self._after)

    def undo(self) -> None:
        self._model._set_page(self._before)
