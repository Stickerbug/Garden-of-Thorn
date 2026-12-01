//! Inspect and copy exact Python containers while holding the GIL.

use pyo3::prelude::*;
use pyo3::types::{
    PyBool, PyByteArray, PyBytes, PyDict, PyFloat, PyInt, PyList, PySequenceMethods, PyString,
};

#[pyfunction]
pub(crate) fn packet_has_binary(data: &Bound<'_, PyAny>) -> Option<bool> {
    scan(data, 32)
}

#[pyfunction]
pub(crate) fn copy_replay_json_tree<'py>(data: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    copy_json_tree(data, 48).ok().flatten()
}

fn copy_json_tree<'py>(
    data: &Bound<'py, PyAny>,
    depth: usize,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    if depth == 0 {
        // Deep or circular values belong to the compatibility encoder.
        return Ok(None);
    }
    if let Ok(dict) = data.downcast_exact::<PyDict>() {
        // Reject custom keys before copying or replacing a colliding key.
        if dict
            .iter()
            .any(|(key, _)| !key.is_exact_instance_of::<PyString>())
        {
            return Ok(None);
        }
        let copied = dict.copy()?;
        for (key, value) in copied.iter() {
            let Some(child) = copy_json_tree(&value, depth - 1)? else {
                return Ok(None);
            };
            if !child.is(&value) {
                copied.set_item(key, child)?;
            }
        }
        return Ok(Some(copied.into_any()));
    }
    if let Ok(list) = data.downcast_exact::<PyList>() {
        let copied = list
            .as_sequence()
            .get_slice(0, list.len())?
            .into_any()
            .downcast_into::<PyList>()?;
        for (index, value) in copied.iter().enumerate() {
            let Some(child) = copy_json_tree(&value, depth - 1)? else {
                return Ok(None);
            };
            if !child.is(&value) {
                copied.set_item(index, child)?;
            }
        }
        return Ok(Some(copied.into_any()));
    }
    // Retain immutable scalars. The legacy encoder handles large integers,
    // special floats, subclasses and values that require default=str.
    let scalar = data.is_none()
        || data.is_exact_instance_of::<PyString>()
        || data.is_exact_instance_of::<PyBool>()
        || (data.is_exact_instance_of::<PyInt>() && data.extract::<i64>().is_ok())
        || (data.is_exact_instance_of::<PyFloat>()
            && data.extract::<f64>().is_ok_and(f64::is_finite));
    Ok(scalar.then(|| data.clone()))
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
