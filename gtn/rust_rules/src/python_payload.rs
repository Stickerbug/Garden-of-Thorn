//! Inspect exact Python containers while holding the GIL.

use pyo3::prelude::*;
use pyo3::types::{PyBool, PyByteArray, PyBytes, PyDict, PyFloat, PyInt, PyList, PyString};

#[pyfunction]
pub(crate) fn packet_has_binary(data: &Bound<'_, PyAny>) -> Option<bool> {
    scan(data, 32)
}

fn scan(data: &Bound<'_, PyAny>, remaining_depth: usize) -> Option<bool> {
    let child_depth = remaining_depth.checked_sub(1)?;
    // A custom value after an attachment still needs the host's traversal.
    let mut binary = false;
    if let Ok(list) = data.downcast_exact::<PyList>() {
        for value in list.iter() {
            binary |= scan(&value, child_depth)?;
        }
    } else if let Ok(dict) = data.downcast_exact::<PyDict>() {
        for (_, value) in dict.iter() {
            binary |= scan(&value, child_depth)?;
        }
    } else if data.is_exact_instance_of::<PyBytes>() || data.is_exact_instance_of::<PyByteArray>() {
        return Some(true);
    } else if !(data.is_none()
        || data.is_exact_instance_of::<PyInt>()
        || data.is_exact_instance_of::<PyString>()
        || data.is_exact_instance_of::<PyBool>()
        || data.is_exact_instance_of::<PyFloat>())
    {
        // Container subclasses and other custom types keep the host's dispatch.
        return None;
    }
    Some(binary)
}
