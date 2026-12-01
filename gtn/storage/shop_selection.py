"""Weighted draws without replacing a selected shop catalog row."""

from collections.abc import Callable, Iterable
from typing import Protocol, TypeVar


class _CatalogRow(Protocol):
    def __getitem__(self, field: str, /) -> int | float | str | None: ...


class _UniformChooser(Protocol):
    def uniform(self, a: float, b: float, /) -> float: ...


_Row = TypeVar('_Row', bound=_CatalogRow)


def weighted_unique_shop_rows(
    rows: Iterable[_Row], count: int, *, new_chooser: Callable[[], _UniformChooser],
) -> list[_Row]:
    pool: list[tuple[_Row, int]] = []
    total = 0
    for row in rows:
        weight = max(0, int(row['shop_weight'] or 0))
        if weight > 0:
            pool.append((row, weight))
            total += weight

    chosen: list[_Row] = []
    chooser = new_chooser()
    while pool and len(chosen) < count:
        pick = chooser.uniform(0, total)
        cursor = 0.0
        selected_index = len(pool) - 1
        for index, (_, weight) in enumerate(pool):
            cursor += weight
            if pick <= cursor:
                selected_index = index
                break
        row, weight = pool.pop(selected_index)
        chosen.append(row)
        total -= weight
    return chosen
