//! Inspect and copy exact Python containers while holding the GIL.

use pyo3::{ffi, prelude::*};
use pyo3::types::{
    PyBool, PyDict, PyFloat, PyInt, PyList, PySequenceMethods, PyString,
};
use std::ptr::{addr_of_mut, null_mut};

#[pyfunction]
pub(crate) fn packet_has_binary(data: &Bound<'_, PyAny>) -> Option<bool> {
    if cfg!(Py_GIL_DISABLED) {
        // A free-threaded interpreter can run with the GIL explicitly disabled.
        return None;
    }
    // The GIL and the live root keep each borrowed list or dict item valid.
    // Exact-type checks and C-API iteration below never run Python callbacks.
    unsafe { scan(data.as_ptr(), 32) }
}

#[pyfunction]
pub(crate) fn copy_replay_json_tree<'py>(data: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    copy_json_tree::<false>(data, 48).ok().flatten()
}

#[pyfunction]
pub(crate) fn copy_replay_json_snapshot<'py>(data: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    copy_json_tree::<true>(data, 48).ok().flatten()
}

fn copy_json_tree<'py, const INT_KEYS: bool>(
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
            if INT_KEYS {
                return copy_json_dict_with_int_keys(dict, depth - 1);
            }
            return Ok(None);
        }
        let copied = dict.copy()?;
        for (key, value) in copied.iter() {
            let Some(child) = copy_json_tree::<INT_KEYS>(&value, depth - 1)? else {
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
            let Some(child) = copy_json_tree::<INT_KEYS>(&value, depth - 1)? else {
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

fn copy_json_dict_with_int_keys<'py>(
    dict: &Bound<'py, PyDict>,
    child_depth: usize,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    let copied = PyDict::new(dict.py());
    for (key, value) in dict.iter() {
        let key = if key.is_exact_instance_of::<PyString>() {
            key
        } else if key.is_exact_instance_of::<PyInt>() && key.extract::<i64>().is_ok() {
            key.str()?.into_any()
        } else {
            return Ok(None);
        };
        let Some(child) = copy_json_tree::<true>(&value, child_depth)? else {
            return Ok(None);
        };
        // JSON takes the last value for duplicate keys, at the first key's position.
        copied.set_item(key, child)?;
    }
    Ok(Some(copied.into_any()))
}

// Call with a live object while holding the GIL. No child escapes the scan.
unsafe fn scan(data: *mut ffi::PyObject, remaining_depth: usize) -> Option<bool> {
    let child_depth = remaining_depth.checked_sub(1)?;
    let kind = unsafe { ffi::Py_TYPE(data) };
    if kind == addr_of_mut!(ffi::PyLong_Type)
        || kind == addr_of_mut!(ffi::PyUnicode_Type)
        || kind == addr_of_mut!(ffi::PyBool_Type)
        || data == unsafe { ffi::Py_None() }
        || kind == addr_of_mut!(ffi::PyFloat_Type)
    {
        return Some(false);
    }
    if kind == addr_of_mut!(ffi::PyBytes_Type) || kind == addr_of_mut!(ffi::PyByteArray_Type) {
        return Some(true);
    }
    // A custom value after an attachment still needs the host's traversal.
    let mut binary = false;
    if kind == addr_of_mut!(ffi::PyList_Type) {
        let length = unsafe { ffi::PyList_Size(data) };
        for index in 0..length {
            // The exact list cannot change, so each index returns a live item.
            let child = unsafe { ffi::PyList_GetItem(data, index) };
            binary |= unsafe { scan(child, child_depth) }?;
        }
    } else if kind == addr_of_mut!(ffi::PyDict_Type) {
        let mut position = 0;
        let mut child = null_mut();
        while unsafe { ffi::PyDict_Next(data, &mut position, null_mut(), &mut child) } != 0 {
            binary |= unsafe { scan(child, child_depth) }?;
        }
    } else {
        // Container subclasses and other custom values use the host's dispatch.
        return None;
    }
    Some(binary)
}
