//! Inspect and copy exact Python containers while holding the GIL.

use pyo3::{ffi, prelude::*};
use pyo3::types::{
    PyBool, PyDict, PyFloat, PyInt, PyList, PySequenceMethods, PyString,
};
use std::collections::HashSet;
use std::ptr::{addr_of_mut, null_mut};

const STRING_KEYS: u8 = 0;
const NORMALIZE_INTEGER_KEYS: u8 = 1;
const PRESERVE_INTEGER_KEYS: u8 = 2;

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
    copy_json_tree::<STRING_KEYS>(data, 48, &mut |_| true).ok().flatten()
}

#[pyfunction]
pub(crate) fn copy_replay_json_snapshot<'py>(data: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    copy_json_tree::<NORMALIZE_INTEGER_KEYS>(data, 48, &mut |_| true).ok().flatten()
}

#[pyfunction]
pub(crate) fn copy_packet_json_tree<'py>(data: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    // Keep integer keys unchanged. Socket.IO writes both 1 and "1" when both
    // are present, while parsed replay snapshots collapse those keys.
    copy_json_tree::<PRESERVE_INTEGER_KEYS>(data, 48, &mut |_| true).ok().flatten()
}

#[pyfunction]
pub(crate) fn copy_room_chat_entry<'py>(data: &Bound<'py, PyDict>) -> Option<Bound<'py, PyAny>> {
    // A memoized deepcopy handles rows whose containers share an identity.
    // Typical rows keep all visited containers in this stack buffer.
    let mut seen = [null_mut(); 12];
    let mut count = 0;
    let mut overflow = HashSet::new();
    let mut visit_container = |ptr| {
        if seen[..count].contains(&ptr) {
            return false;
        }
        if let Some(slot) = seen.get_mut(count) {
            *slot = ptr;
            count += 1;
            true
        } else {
            overflow.insert(ptr)
        }
    };
    copy_json_tree::<STRING_KEYS>(data.as_any(), 48, &mut visit_container).ok().flatten()
}

/// Copy a plain-text prediction log, keeping each immutable line in Python.
#[pyfunction]
pub(crate) fn copy_prediction_log<'py>(
    value: &Bound<'py, PyAny>,
    memo: &Bound<'py, PyDict>,
) -> Option<Bound<'py, PyList>> {
    let lines = value.downcast_exact::<PyList>().ok()?;
    for line in lines.iter() {
        if !line.is_exact_instance_of::<PyString>() || memo.contains(line.as_ptr() as usize).ok()? {
            return None;
        }
    }
    lines.as_sequence().get_slice(0, lines.len()).ok()?.into_any().downcast_into().ok()
}

/// Diff already-normalized replay values without converting them out of Python.
#[pyfunction]
pub(crate) fn replay_state_delta<'py>(
    previous: &Bound<'py, PyAny>,
    current: &Bound<'py, PyAny>,
    unchanged: &Bound<'py, PyAny>,
) -> Option<Bound<'py, PyAny>> {
    diff_json_tree(previous, current, 48)
        .map(|patch| patch.map_or_else(|| unchanged.clone(), Bound::into_any))
}

/// Apply a normalized replay patch while sharing the untouched Python values.
#[pyfunction]
pub(crate) fn apply_replay_state_delta<'py>(
    previous: &Bound<'py, PyAny>,
    patch: &Bound<'py, PyAny>,
) -> Option<Bound<'py, PyAny>> {
    apply_delta(Some(previous), patch, 48)
}

fn apply_delta<'py>(
    previous: Option<&Bound<'py, PyAny>>,
    patch: &Bound<'py, PyAny>,
    depth: usize,
) -> Option<Bound<'py, PyAny>> {
    let depth = depth.checked_sub(1)?;
    let patch = patch.downcast_exact::<PyDict>().ok()?;
    let py = patch.py();
    if let Some(value) = patch.get_item(pyo3::intern!(py, "$set")).ok()? {
        return Some(value);
    }
    if let Some(spec) = patch.get_item(pyo3::intern!(py, "$list")).ok()? {
        let previous = previous?.downcast_exact::<PyList>().ok()?;
        let spec = spec.downcast_exact::<PyDict>().ok()?;
        let start = spec.get_item(pyo3::intern!(py, "start")).ok()??;
        let items = spec.get_item(pyo3::intern!(py, "items")).ok()??;
        let start = start.downcast_exact::<PyInt>().ok()?.extract::<isize>().ok()?;
        let items = items.downcast_exact::<PyList>().ok()?;
        let prefix = (start.max(0) as usize).min(previous.len());
        let base = previous.as_sequence().get_slice(0, prefix).ok()?;
        base.set_slice(prefix, prefix, items.as_any()).ok()?;
        return Some(base.into_any());
    }
    if let Some(changes) = patch.get_item(pyo3::intern!(py, "$items")).ok()? {
        let previous = previous?.downcast_exact::<PyList>().ok()?;
        let base = previous.as_sequence().get_slice(0, previous.len()).ok()?
            .into_any().downcast_into::<PyList>().ok()?;
        for (index, child) in changes.downcast_exact::<PyDict>().ok()?.iter() {
            // The compatibility reader handles indices beyond the normalized form.
            let index = index.downcast_exact::<PyString>().ok()?.to_str().ok()?
                .parse::<usize>().ok()?;
            if index < base.len() {
                let prior = base.get_item(index).ok()?;
                let value = apply_delta(Some(&prior), &child, depth)?;
                base.set_item(index, value).ok()?;
            }
        }
        return Some(base.into_any());
    }
    if let Some(changes) = patch.get_item(pyo3::intern!(py, "$dict")).ok()? {
        let base = previous?.downcast_exact::<PyDict>().ok()?.copy().ok()?;
        if let Some(remove) = patch.get_item(pyo3::intern!(py, "$remove")).ok()? {
            for key in remove.downcast_exact::<PyList>().ok()?.iter() {
                if !key.is_exact_instance_of::<PyString>() {
                    return None;
                }
                if base.contains(&key).ok()? {
                    base.del_item(key).ok()?;
                }
            }
        }
        for (key, child) in changes.downcast_exact::<PyDict>().ok()?.iter() {
            if !key.is_exact_instance_of::<PyString>() {
                return None;
            }
            let prior = base.get_item(&key).ok()?;
            let value = apply_delta(prior.as_ref(), &child, depth)?;
            base.set_item(key, value).ok()?;
        }
        return Some(base.into_any());
    }
    None
}

// Outer None requests the compatibility path. Inner None means no change.
fn diff_json_tree<'py>(
    previous: &Bound<'py, PyAny>,
    current: &Bound<'py, PyAny>,
    depth: usize,
) -> Option<Option<Bound<'py, PyDict>>> {
    let child_depth = depth.checked_sub(1)?;
    // Use Python equality, including the container shortcut for shared objects
    // and direct scalar equality for NaN, booleans and mixed numeric types.
    if previous.eq(current).ok()? {
        return Some(None);
    }
    let py = current.py();
    let patch = PyDict::new(py);
    if let (Ok(previous), Ok(current)) = (
        previous.downcast_exact::<PyDict>(),
        current.downcast_exact::<PyDict>(),
    ) {
        let changed = PyDict::new(py);
        let mut added = 0;
        for (key, value) in current.iter() {
            if let Some(prior) = previous.get_item(&key).ok()? {
                if let Some(child) = diff_json_tree(&prior, &value, child_depth)? {
                    changed.set_item(key, child).ok()?;
                }
            } else {
                let child = PyDict::new(py);
                child.set_item(pyo3::intern!(py, "$set"), value).ok()?;
                changed.set_item(key, child).ok()?;
                added += 1;
            }
        }
        patch.set_item(pyo3::intern!(py, "$dict"), changed).ok()?;
        if previous.len() != current.len() - added {
            let removed = PyList::empty(py);
            for (key, _) in previous.iter() {
                if !current.contains(&key).ok()? {
                    removed.append(key).ok()?;
                }
            }
            patch.set_item(pyo3::intern!(py, "$remove"), removed).ok()?;
        }
    } else if let (Ok(previous), Ok(current)) = (
        previous.downcast_exact::<PyList>(),
        current.downcast_exact::<PyList>(),
    ) {
        let pairs = previous.iter().zip(current.iter());
        if previous.len() == current.len() {
            let changed = PyDict::new(py);
            for (index, (prior, value)) in pairs.enumerate() {
                if let Some(child) = diff_json_tree(&prior, &value, child_depth)? {
                    changed.set_item(index.to_string(), child).ok()?;
                }
            }
            patch.set_item(pyo3::intern!(py, "$items"), changed).ok()?;
        } else {
            let mut prefix = 0;
            for (prior, value) in pairs {
                if !prior.eq(&value).ok()? {
                    break;
                }
                prefix += 1;
            }
            let tail = current.as_sequence().get_slice(prefix, current.len()).ok()?;
            let range = PyDict::new(py);
            range.set_item(pyo3::intern!(py, "start"), prefix).ok()?;
            range.set_item(pyo3::intern!(py, "items"), tail).ok()?;
            patch.set_item(pyo3::intern!(py, "$list"), range).ok()?;
        }
    } else {
        patch.set_item(pyo3::intern!(py, "$set"), current).ok()?;
    }
    Some(Some(patch))
}

fn dictionary_has_supported_keys<const KEYS: u8>(dict: &Bound<'_, PyDict>) -> bool {
    if cfg!(Py_GIL_DISABLED) {
        return dict.iter().all(|(key, _)| {
            key.is_exact_instance_of::<PyString>()
                || (KEYS == PRESERVE_INTEGER_KEYS && key.is_exact_instance_of::<PyInt>())
        });
    }
    let mut position = 0;
    let mut key = null_mut();
    // The live dictionary is locked by the GIL, and this scan calls no Python code.
    while unsafe { ffi::PyDict_Next(dict.as_ptr(), &mut position, &mut key, null_mut()) } != 0 {
        let kind = unsafe { ffi::Py_TYPE(key) };
        if !(kind == addr_of_mut!(ffi::PyUnicode_Type)
            || (KEYS == PRESERVE_INTEGER_KEYS && kind == addr_of_mut!(ffi::PyLong_Type)))
        {
            return false;
        }
    }
    true
}

fn copy_json_tree<'py, const KEYS: u8>(
    data: &Bound<'py, PyAny>,
    depth: usize,
    visit: &mut impl FnMut(*mut ffi::PyObject) -> bool,
) -> PyResult<Option<Bound<'py, PyAny>>> {
    if depth == 0 {
        // Deep or circular values belong to the compatibility encoder.
        return Ok(None);
    }
    if let Ok(dict) = data.downcast_exact::<PyDict>() {
        if !visit(data.as_ptr()) {
            return Ok(None);
        }
        // Reject custom keys before copying or replacing a colliding key.
        if !dictionary_has_supported_keys::<KEYS>(dict) {
            if KEYS == NORMALIZE_INTEGER_KEYS {
                return copy_json_dict_with_int_keys(dict, depth - 1, visit);
            }
            return Ok(None);
        }
        let copied = dict.copy()?;
        for (key, value) in copied.iter() {
            let Some(child) = copy_json_tree::<KEYS>(&value, depth - 1, visit)? else {
                return Ok(None);
            };
            if !child.is(&value) {
                copied.set_item(key, child)?;
            }
        }
        return Ok(Some(copied.into_any()));
    }
    if let Ok(list) = data.downcast_exact::<PyList>() {
        if !visit(data.as_ptr()) {
            return Ok(None);
        }
        let copied = list
            .as_sequence()
            .get_slice(0, list.len())?
            .into_any()
            .downcast_into::<PyList>()?;
        for (index, value) in copied.iter().enumerate() {
            let Some(child) = copy_json_tree::<KEYS>(&value, depth - 1, visit)? else {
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
    visit: &mut impl FnMut(*mut ffi::PyObject) -> bool,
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
        let Some(child) = copy_json_tree::<NORMALIZE_INTEGER_KEYS>(&value, child_depth, visit)? else {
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
