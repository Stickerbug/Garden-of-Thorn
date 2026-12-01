//! Ordered card-zone rules that can run independently of the Python host.

use std::collections::HashMap;

/// Locate the original instances in the order selected by the command.
/// The remainder stays in deck order. An old deck with duplicate IDs keeps the
/// last instance of each ID in the position introduced by its first occurrence.
pub fn reorder_deck(deck: &[i64], requested: &[i64]) -> Vec<usize> {
    if requested.is_empty() {
        return (0..deck.len()).collect();
    }

    let mut positions = HashMap::with_capacity(deck.len());
    for (index, &id) in deck.iter().enumerate() {
        positions.insert(id, index);
    }

    let mut result = Vec::with_capacity(positions.len());
    result.extend(requested.iter().filter_map(|id| positions.remove(id)));
    result.extend(deck.iter().filter_map(|id| positions.remove(id)));
    result
}

#[cfg(feature = "python")]
mod python {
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

    #[pymodule]
    fn _gtn_rules(module: &Bound<'_, PyModule>) -> PyResult<()> {
        module.add("ABI_VERSION", 1)?;
        module.add_function(wrap_pyfunction!(reorder_deck_indices, module)?)
    }
}

#[cfg(test)]
mod tests {
    use super::reorder_deck;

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
}
