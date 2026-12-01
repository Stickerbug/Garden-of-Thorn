//! Ordered card-zone rules that can run independently of the Python host.

use std::collections::{HashMap, VecDeque};

pub struct OrderedPile<T> {
    cards: VecDeque<T>,
}

impl<T> OrderedPile<T> {
    pub fn new(cards: impl IntoIterator<Item = T>) -> Self {
        Self {
            cards: cards.into_iter().collect(),
        }
    }

    /// A shuffled block arrives in the already selected order.
    pub fn place(&mut self, cards: impl DoubleEndedIterator<Item = T>, bottom: bool) {
        if bottom {
            self.cards.extend(cards);
        } else {
            for card in cards.rev() {
                self.cards.push_front(card);
            }
        }
    }

    pub fn draw(&mut self, count: usize) -> impl ExactSizeIterator<Item = T> + '_ {
        self.cards.drain(..count.min(self.cards.len()))
    }

    pub fn cards(&self) -> impl Iterator<Item = &T> {
        self.cards.iter()
    }

    pub fn into_cards(self) -> impl ExactSizeIterator<Item = T> {
        self.cards.into_iter()
    }
}

pub enum PileCommand {
    Place { cards: Vec<i64>, bottom: bool },
    Reorder(Vec<i64>),
    Draw(usize),
}

pub struct OrderedDeck {
    pile: OrderedPile<i64>,
    positions: HashMap<i64, usize>,
    reordered: VecDeque<i64>,
}

impl OrderedDeck {
    pub fn new(cards: impl IntoIterator<Item = i64>) -> Self {
        Self {
            pile: OrderedPile::new(cards),
            positions: HashMap::new(),
            reordered: VecDeque::new(),
        }
    }

    fn reorder(&mut self, requested: &[i64]) {
        if requested.is_empty() {
            return;
        }
        let deck = &self.pile.cards;
        self.reordered.clear();
        self.reordered.reserve(deck.len());
        visit_reordered_positions(deck.iter().copied(), requested, &mut self.positions, |index| {
            self.reordered.push_back(deck[index]);
        });
        std::mem::swap(&mut self.pile.cards, &mut self.reordered);
    }

    pub fn cards(&self) -> impl Iterator<Item = &i64> {
        self.pile.cards()
    }

    /// Execute one deck's commands in order and return the draws in that order.
    pub fn apply<'a>(&mut self, commands: impl IntoIterator<Item = &'a PileCommand>) -> Vec<Vec<i64>> {
        let mut draws = Vec::new();
        for command in commands {
            match command {
                PileCommand::Place { cards, bottom } => {
                    self.pile.place(cards.iter().copied(), *bottom);
                }
                PileCommand::Reorder(ids) => self.reorder(ids),
                PileCommand::Draw(count) => draws.push(self.pile.draw(*count).collect()),
            }
        }
        draws
    }
}

/// Locate the original instances in the order selected by the command.
/// The remainder stays in deck order. An old deck with duplicate IDs keeps the
/// last instance of each ID in the position introduced by its first occurrence.
pub fn reorder_deck(deck: &[i64], requested: &[i64]) -> Vec<usize> {
    if requested.is_empty() {
        return (0..deck.len()).collect();
    }
    let mut positions = HashMap::new();
    let mut result = Vec::with_capacity(deck.len());
    visit_reordered_positions(deck.iter().copied(), requested, &mut positions, |index| {
        result.push(index);
    });
    result
}

fn visit_reordered_positions(
    deck: impl ExactSizeIterator<Item = i64> + Clone,
    requested: &[i64],
    positions: &mut HashMap<i64, usize>,
    mut visit: impl FnMut(usize),
) {
    positions.clear();
    positions.reserve(deck.len());
    for (index, id) in deck.clone().enumerate() {
        positions.insert(id, index);
    }
    for id in requested.iter().copied().chain(deck) {
        if let Some(index) = positions.remove(&id) {
            visit(index);
        }
    }
}

#[cfg(feature = "python")]
mod python {
    use super::{OrderedDeck, OrderedPile, PileCommand};
    use pyo3::exceptions::PyValueError;
    use pyo3::prelude::*;
    use pyo3::types::{PyInt, PyList, PyModule};

    fn read_ids(values: &Bound<'_, PyList>) -> Option<Vec<i64>> {
        values
            .iter()
            .map(|value| {
                // Python booleans, subclasses and unbounded ints keep their host semantics.
                if value.is_exact_instance_of::<PyInt>() {
                    value.extract::<i64>().ok()
                } else {
                    None
                }
            })
            .collect()
    }

    #[pyfunction]
    fn reorder_deck_indices(
        deck_ids: &Bound<'_, PyList>,
        requested_ids: &Bound<'_, PyList>,
    ) -> Option<Vec<usize>> {
        let deck = read_ids(deck_ids)?;
        let requested = read_ids(requested_ids)?;
        Some(super::reorder_deck(&deck, &requested))
    }

    #[pyfunction]
    fn place_pile_cards<'py>(
        pile: &Bound<'py, PyList>,
        incoming: &Bound<'py, PyList>,
        bottom: bool,
    ) -> PyResult<Bound<'py, PyList>> {
        let mut deck = OrderedPile::new(pile.iter());
        deck.place(incoming.iter(), bottom);
        PyList::new(pile.py(), deck.into_cards())
    }

    #[pyfunction]
    fn exchange_opening_cards<'py>(
        pile: &Bound<'py, PyList>,
        returned: &Bound<'py, PyList>,
        count: usize,
    ) -> PyResult<(Bound<'py, PyList>, Bound<'py, PyList>)> {
        let mut deck = OrderedPile::new(pile.iter());
        let drawn = PyList::new(pile.py(), deck.draw(count))?;
        deck.place(returned.iter(), true);
        let remaining = PyList::new(pile.py(), deck.into_cards())?;
        Ok((drawn, remaining))
    }

    #[pyclass(name = "OrderedDeck", module = "_gtn_rules")]
    struct PythonDeck {
        deck: OrderedDeck,
    }

    fn deck_ids(values: &Bound<'_, PyList>) -> PyResult<Vec<i64>> {
        read_ids(values).ok_or_else(|| PyValueError::new_err("Expected exact signed 64-bit card IDs"))
    }

    #[pyclass(frozen, module = "_gtn_rules")]
    struct DeckCommand(PileCommand);

    #[pymethods]
    impl DeckCommand {
        #[staticmethod]
        fn place(cards: &Bound<'_, PyList>, bottom: bool) -> PyResult<Self> {
            Ok(Self(PileCommand::Place {
                cards: deck_ids(cards)?,
                bottom,
            }))
        }

        #[staticmethod]
        fn draw(count: usize) -> Self {
            Self(PileCommand::Draw(count))
        }

        #[staticmethod]
        fn reorder(ids: &Bound<'_, PyList>) -> PyResult<Self> {
            Ok(Self(PileCommand::Reorder(deck_ids(ids)?)))
        }
    }

    #[pymethods]
    impl PythonDeck {
        #[new]
        fn new(cards: &Bound<'_, PyList>) -> PyResult<Self> {
            Ok(Self {
                deck: OrderedDeck::new(deck_ids(cards)?),
            })
        }

        fn apply(&mut self, py: Python<'_>, commands: Vec<Py<DeckCommand>>) -> Vec<Vec<i64>> {
            py.allow_threads(|| self.deck.apply(commands.iter().map(|command| &command.get().0)))
        }

        fn snapshot(&self) -> Vec<i64> {
            self.deck.cards().copied().collect()
        }
    }

    #[pymodule]
    fn _gtn_rules(module: &Bound<'_, PyModule>) -> PyResult<()> {
        module.add("ABI_VERSION", 3)?;
        module.add_function(wrap_pyfunction!(reorder_deck_indices, module)?)?;
        module.add_function(wrap_pyfunction!(place_pile_cards, module)?)?;
        module.add_function(wrap_pyfunction!(exchange_opening_cards, module)?)?;
        module.add_class::<DeckCommand>()?;
        module.add_class::<PythonDeck>()
    }
}

#[cfg(test)]
mod tests {
    use super::{reorder_deck, OrderedDeck, PileCommand};

    #[test]
    fn partial_order_ignores_unknown_and_repeated_ids() {
        assert_eq!(reorder_deck(&[7, 1, 8, 4], &[4, 0, 8, 4]), [3, 2, 0, 1]);
    }

    #[test]
    fn legacy_duplicate_ids_keep_the_last_instance_in_the_first_slot() {
        assert_eq!(reorder_deck(&[7, 1, 7, 4], &[4]), [3, 2, 1]);
        assert_eq!(reorder_deck(&[7, 1, 7, 4], &[7]), [2, 1, 3]);
    }

    #[test]
    fn empty_submission_preserves_every_instance() {
        assert_eq!(reorder_deck(&[7, 7], &[]), [0, 1]);
        assert!(reorder_deck(&[], &[1, 2]).is_empty());
    }

    #[test]
    fn commands_share_one_pile_and_preserve_block_order() {
        let mut deck = OrderedDeck::new([10, 20, 30]);
        deck.apply(&[
            PileCommand::Place { cards: vec![40, 50], bottom: false },
            PileCommand::Place { cards: vec![60, 70], bottom: true },
        ]);
        let draws = deck.apply(&[
            PileCommand::Draw(2),
            PileCommand::Reorder(vec![70, 99, 30, 70]),
            PileCommand::Reorder(vec![70, 99]),
            PileCommand::Draw(3),
            PileCommand::Draw(9),
        ]);
        assert_eq!(draws, [vec![40, 50], vec![70, 30, 10], vec![20, 60]]);
        assert_eq!(deck.apply(&[PileCommand::Draw(1)]), [Vec::<i64>::new()]);
    }
}
