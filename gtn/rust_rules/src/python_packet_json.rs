//! Encode exact built-in state trees using Socket.IO's compact ASCII JSON.
//!
//! The host handles binary packets, custom types and unusual payloads.
use pyo3::{ffi, prelude::*};
use std::ffi::CStr;
use std::io::Write;
use std::ptr::{addr_of_mut, null, null_mut};

const MAX_BYTES: usize = 4 * 1024 * 1024;
const MAX_DEPTH: usize = 32;
// Leave room for the enclosing delimiters and the longest scalar.
const OUTPUT_LIMIT: usize = MAX_BYTES - MAX_DEPTH - 32;

#[pyfunction]
pub(crate) fn encode_state_update<'py>(data: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    if cfg!(Py_GIL_DISABLED) {
        return None;
    }
    let mut bytes = Vec::with_capacity(4096);
    bytes.push(b'2'); // Socket.IO EVENT in the root namespace, without an ACK id.
    // The GIL and root keep all borrowed children alive. Exact built-in values
    // use CPython conversions that don't invoke Python callbacks.
    unsafe { value(data.as_ptr(), &mut bytes, MAX_DEPTH)? };
    let encoded = unsafe {
        ffi::PyUnicode_DecodeASCII(bytes.as_ptr().cast(), bytes.len().try_into().ok()?, null())
    };
    unsafe { Bound::from_owned_ptr_or_err(data.py(), encoded) }.ok()
}

unsafe fn value(obj: *mut ffi::PyObject, bytes: &mut Vec<u8>, depth: usize) -> Option<()> {
    let remaining = depth.checked_sub(1)?;
    if bytes.len() >= OUTPUT_LIMIT {
        return None;
    }
    let kind = unsafe { ffi::Py_TYPE(obj) };
    if kind == addr_of_mut!(ffi::PyUnicode_Type) {
        unsafe { quote(obj, bytes) }
    } else if kind == addr_of_mut!(ffi::PyLong_Type) {
        unsafe { integer(obj, bytes) }
    } else if kind == addr_of_mut!(ffi::PyList_Type) {
        bytes.push(b'[');
        let length = unsafe { ffi::PyList_Size(obj) };
        for index in 0..length {
            if index != 0 {
                bytes.push(b',');
            }
            let child = unsafe { ffi::PyList_GetItem(obj, index) };
            unsafe { value(child, bytes, remaining) }?;
        }
        bytes.push(b']');
        Some(())
    } else if kind == addr_of_mut!(ffi::PyDict_Type) {
        bytes.push(b'{');
        let mut position = 0;
        let mut key = null_mut();
        let mut child = null_mut();
        let mut first = true;
        while unsafe { ffi::PyDict_Next(obj, &mut position, &mut key, &mut child) } != 0 {
            if !first {
                bytes.push(b',');
            }
            first = false;
            let kind = unsafe { ffi::Py_TYPE(key) };
            if kind == addr_of_mut!(ffi::PyUnicode_Type) {
                unsafe { quote(key, bytes) }?;
            } else if kind == addr_of_mut!(ffi::PyLong_Type)
                || kind == addr_of_mut!(ffi::PyFloat_Type)
                || kind == addr_of_mut!(ffi::PyBool_Type)
                || key == unsafe { ffi::Py_None() }
            {
                bytes.push(b'"');
                unsafe { value(key, bytes, remaining) }?;
                bytes.push(b'"');
            } else {
                return None;
            }
            bytes.push(b':');
            unsafe { value(child, bytes, remaining) }?;
        }
        bytes.push(b'}');
        Some(())
    } else if kind == addr_of_mut!(ffi::PyFloat_Type) {
        unsafe { float(obj, bytes) }
    } else if kind == addr_of_mut!(ffi::PyBool_Type) {
        bytes.extend_from_slice(if unsafe { ffi::Py_IsTrue(obj) } != 0 {
            b"true"
        } else {
            b"false"
        });
        Some(())
    } else if obj == unsafe { ffi::Py_None() } {
        bytes.extend_from_slice(b"null");
        Some(())
    } else {
        None
    }
}

unsafe fn integer(obj: *mut ffi::PyObject, bytes: &mut Vec<u8>) -> Option<()> {
    let mut overflow = 0;
    let number = unsafe { ffi::PyLong_AsLongLongAndOverflow(obj, &mut overflow) };
    if overflow != 0 {
        return None;
    }
    if (0..=9).contains(&number) {
        bytes.push(b'0' + number as u8);
        Some(())
    } else {
        write!(bytes, "{number}").ok()
    }
}

unsafe fn float(obj: *mut ffi::PyObject, bytes: &mut Vec<u8>) -> Option<()> {
    let number = unsafe { ffi::PyFloat_AsDouble(obj) };
    let literal: &[u8] = if number == 0.0 {
        if number.is_sign_negative() {
            b"-0.0"
        } else {
            b"0.0"
        }
    } else if number == 1.0 {
        b"1.0"
    } else if number == f64::INFINITY {
        b"Infinity"
    } else if number == f64::NEG_INFINITY {
        b"-Infinity"
    } else if number.is_nan() {
        b"NaN"
    } else {
        // Use CPython's representation for exponent notation and rounding.
        let text = unsafe {
            ffi::PyOS_double_to_string(number, b'r' as _, 0, ffi::Py_DTSF_ADD_DOT_0, null_mut())
        };
        if text.is_null() {
            unsafe { ffi::PyErr_Clear() };
            return None;
        }
        bytes.extend_from_slice(unsafe { CStr::from_ptr(text) }.to_bytes());
        unsafe { ffi::PyMem_Free(text.cast()) };
        return Some(());
    };
    bytes.extend_from_slice(literal);
    Some(())
}

unsafe fn quote(obj: *mut ffi::PyObject, bytes: &mut Vec<u8>) -> Option<()> {
    let available = OUTPUT_LIMIT.saturating_sub(bytes.len());
    if unsafe { ffi::PyUnicode_GetLength(obj) } as usize >= available {
        return None;
    }
    let mut length = 0;
    let text = unsafe { ffi::PyUnicode_AsUTF8AndSize(obj, &mut length) };
    if text.is_null() {
        // CPython handles surrogate strings via its standard encoder.
        unsafe { ffi::PyErr_Clear() };
        return None;
    }
    if length as usize >= available {
        return None;
    }
    let text = unsafe { std::slice::from_raw_parts(text.cast::<u8>(), length as usize) };
    bytes.push(b'"');
    if text.iter().all(|&byte| (32..127).contains(&byte) && byte != b'"' && byte != b'\\') {
        bytes.extend_from_slice(text);
    } else {
        // PyUnicode_AsUTF8AndSize returns a validated UTF-8 view.
        for character in unsafe { std::str::from_utf8_unchecked(text) }.chars() {
            // One Unicode scalar can emit two six-byte escapes.
            if bytes.len() >= OUTPUT_LIMIT - 12 {
                return None;
            }
            match character {
                '"' => bytes.extend_from_slice(b"\\\""),
                '\\' => bytes.extend_from_slice(b"\\\\"),
                '\n' => bytes.extend_from_slice(b"\\n"),
                '\r' => bytes.extend_from_slice(b"\\r"),
                '\t' => bytes.extend_from_slice(b"\\t"),
                '\u{0008}' => bytes.extend_from_slice(b"\\b"),
                '\u{000c}' => bytes.extend_from_slice(b"\\f"),
                ' '..='~' => bytes.push(character as u8),
                _ => {
                    let mut units = [0; 2];
                    for &mut unit in character.encode_utf16(&mut units) {
                        let hex = b"0123456789abcdef";
                        bytes.extend_from_slice(&[
                            b'\\', b'u', hex[usize::from(unit >> 12)],
                            hex[usize::from(unit >> 8 & 15)], hex[usize::from(unit >> 4 & 15)],
                            hex[usize::from(unit & 15)],
                        ]);
                    }
                }
            }
        }
    }
    bytes.push(b'"');
    Some(())
}
