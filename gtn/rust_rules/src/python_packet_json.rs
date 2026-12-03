//! Encode exact built-in state trees for Socket.IO and Story persistence.
//!
//! The host handles binary packets, custom types and unusual payloads.
use pyo3::{ffi, prelude::*};
use pyo3::types::{PyDict, PyInt, PyList, PyString};
use std::cell::Cell;
use std::collections::HashMap;
use std::ffi::CStr;
use std::io::Write;
use std::ptr::{addr_of_mut, null, null_mut};

const MAX_BYTES: usize = 4 * 1024 * 1024;
const INITIAL_BYTES: usize = 4096;
const MAX_RETAINED_BYTES: usize = 256 * 1024;
const MAX_DEPTH: usize = 32;
// Leave room for the enclosing delimiters and the longest scalar.
const OUTPUT_LIMIT: usize = MAX_BYTES - MAX_DEPTH - 32;
const KEY_CACHE_SLOTS: usize = 128;
const MAX_CACHED_KEY_BYTES: usize = 64;
type KeyCache = [(*mut ffi::PyObject, u32, u32); KEY_CACHE_SLOTS];

thread_local! {
    static ENCODE_BUFFER: Cell<Vec<u8>> = const { Cell::new(Vec::new()) };
}

trait JsonOutput {
    const SPACED: bool;

    fn len(&self) -> usize;
    fn push(&mut self, byte: u8);
    fn extend_from_slice(&mut self, bytes: &[u8]);
    fn repeat_key(&mut self, start: usize, end: usize);
    fn write_integer(&mut self, number: i64) -> Option<()>;
}

impl JsonOutput for Vec<u8> {
    const SPACED: bool = false;

    fn len(&self) -> usize {
        Vec::len(self)
    }

    fn push(&mut self, byte: u8) {
        Vec::push(self, byte);
    }

    fn extend_from_slice(&mut self, bytes: &[u8]) {
        Vec::extend_from_slice(self, bytes);
    }

    fn repeat_key(&mut self, start: usize, end: usize) {
        self.extend_from_within(start..end);
    }

    fn write_integer(&mut self, number: i64) -> Option<()> {
        write!(self, "{number}").ok()
    }
}

struct JsonByteCount(usize);

impl JsonOutput for JsonByteCount {
    const SPACED: bool = true;

    fn len(&self) -> usize {
        self.0
    }

    fn push(&mut self, _byte: u8) {
        self.0 += 1;
    }

    fn extend_from_slice(&mut self, bytes: &[u8]) {
        self.0 += bytes.len();
    }

    fn repeat_key(&mut self, start: usize, end: usize) {
        self.0 += end - start;
    }

    fn write_integer(&mut self, number: i64) -> Option<()> {
        self.0 += number.unsigned_abs().checked_ilog10()? as usize + 1 + usize::from(number < 0);
        Some(())
    }
}

#[pyfunction]
pub(crate) fn encode_state_update<'py>(data: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    encode::<true>(data, b"2") // Socket.IO EVENT in the root namespace, without an ACK id.
}

#[pyfunction]
pub(crate) fn encode_packet_fragment<'py>(data: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    encode::<true>(data, b"")
}

/// Return (row, earlier literal row) pairs using the stock JSON comparison.
#[pyfunction]
pub(crate) fn deck_reference_pairs(deck: &Bound<'_, PyList>) -> Option<Vec<(usize, usize)>> {
    if cfg!(Py_GIL_DISABLED) || !deck.is_exact_instance_of::<PyList>() || deck.len() > 160 {
        return None;
    }
    let def_key = PyString::intern(deck.py(), "def_id");
    let instance_key = PyString::intern(deck.py(), "instance_id");
    let mut bytes = Vec::with_capacity(INITIAL_BYTES);
    let mut first_rows: HashMap<Vec<u8>, usize> = HashMap::new();
    let mut key_bytes = 0;
    let mut references = Vec::new();

    for index in 0..deck.len() {
        let card = deck.get_item(index).ok()?;
        if !card.is_exact_instance_of::<PyDict>() {
            return None;
        }
        let card = card.downcast::<PyDict>().ok()?;
        let def_id = card.get_item(&def_key).ok()??;
        let instance_id = card.get_item(&instance_key).ok()??;
        if !def_id.is_exact_instance_of::<PyString>() || !instance_id.is_exact_instance_of::<PyInt>()
            || instance_id.extract::<i64>().ok()?.unsigned_abs() >= (1 << 53)
        {
            return None;
        }

        bytes.clear();
        let mut key_cache = [(null_mut(), 0, 0); KEY_CACHE_SLOTS];
        // Preserve key order and replace the two identifier values in place.
        // The root and its items are alive, and only exact built-ins reach this writer.
        unsafe {
            dictionary::<true, _>(card.as_ptr(), &mut bytes, MAX_DEPTH - 1, &mut key_cache, |key, child| {
                if (child == def_id.as_ptr() && matches_unicode_key(key, def_key.as_ptr()))
                    || (child == instance_id.as_ptr() && matches_unicode_key(key, instance_key.as_ptr()))
                {
                    ffi::Py_None()
                } else {
                    child
                }
            })?;
        }
        if let Some(&first) = first_rows.get(bytes.as_slice()) {
            references.push((index, first));
        } else {
            key_bytes += bytes.len();
            if key_bytes > MAX_BYTES {
                return None;
            }
            first_rows.insert(bytes.clone(), index);
        }
    }
    Some(references)
}

unsafe fn matches_unicode_key(key: *mut ffi::PyObject, name: *mut ffi::PyObject) -> bool {
    key == name || (unsafe { ffi::Py_TYPE(key) } == addr_of_mut!(ffi::PyUnicode_Type)
        && unsafe { ffi::PyUnicode_Compare(key, name) } == 0)
}

#[pyfunction]
pub(crate) fn encode_story_storage_json<'py>(data: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    encode::<false>(data, b"")
}

#[pyfunction]
pub(crate) fn replay_state_json_size(data: &Bound<'_, PyAny>) -> Option<usize> {
    // Replay accounting uses json.dumps' default separators and counts UTF-8 bytes.
    if cfg!(Py_GIL_DISABLED) {
        return None;
    }
    let mut count = JsonByteCount(0);
    encode_value::<false, _>(data, &mut count)?;
    Some(count.0)
}

fn encode<'py, const ASCII: bool>(
    data: &Bound<'py, PyAny>,
    prefix: &[u8],
) -> Option<Bound<'py, PyAny>> {
    if cfg!(Py_GIL_DISABLED) {
        return None;
    }
    // Own the buffer during encoding so nested calls can borrow their own storage.
    let mut bytes = ENCODE_BUFFER.try_with(Cell::take).unwrap_or_default();
    bytes.reserve(INITIAL_BYTES);
    bytes.extend_from_slice(prefix);
    let result = encode_value::<ASCII, _>(data, &mut bytes).and_then(|()| {
        let length = bytes.len().try_into().ok()?;
        let encoded = unsafe {
            if ASCII {
                ffi::PyUnicode_DecodeASCII(bytes.as_ptr().cast(), length, null())
            } else {
                ffi::PyUnicode_DecodeUTF8(bytes.as_ptr().cast(), length, null())
            }
        };
        unsafe { Bound::from_owned_ptr_or_err(data.py(), encoded) }.ok()
    });
    if bytes.capacity() <= MAX_RETAINED_BYTES {
        bytes.clear();
        let _ = ENCODE_BUFFER.try_with(|buffer| buffer.set(bytes));
    }
    result
}

fn encode_value<const ASCII: bool, O: JsonOutput>(data: &Bound<'_, PyAny>, bytes: &mut O) -> Option<()> {
    // The GIL and root keep all borrowed children alive. Exact built-in values
    // use CPython conversions that don't invoke Python callbacks.
    let mut key_cache = [(null_mut(), 0, 0); KEY_CACHE_SLOTS];
    unsafe { value::<ASCII, O>(data.as_ptr(), bytes, MAX_DEPTH, &mut key_cache) }
}

unsafe fn value<const ASCII: bool, O: JsonOutput>(
    obj: *mut ffi::PyObject,
    bytes: &mut O,
    depth: usize,
    key_cache: &mut KeyCache,
) -> Option<()> {
    let remaining = depth.checked_sub(1)?;
    if bytes.len() >= OUTPUT_LIMIT {
        return None;
    }
    let kind = unsafe { ffi::Py_TYPE(obj) };
    // Story rules also hold in-memory tuples, serialized as JSON arrays.
    let tuple = !ASCII && kind == addr_of_mut!(ffi::PyTuple_Type);
    if kind == addr_of_mut!(ffi::PyUnicode_Type) {
        unsafe { quote::<ASCII, O>(obj, bytes) }
    } else if kind == addr_of_mut!(ffi::PyLong_Type) {
        unsafe { integer(obj, bytes) }
    } else if kind == addr_of_mut!(ffi::PyList_Type) || tuple {
        bytes.push(b'[');
        let length = unsafe {
            if tuple {
                ffi::PyTuple_Size(obj)
            } else {
                ffi::PyList_Size(obj)
            }
        };
        for index in 0..length {
            if index != 0 {
                bytes.push(b',');
                if O::SPACED {
                    bytes.push(b' ');
                }
            }
            let child = unsafe {
                if tuple {
                    ffi::PyTuple_GetItem(obj, index)
                } else {
                    ffi::PyList_GetItem(obj, index)
                }
            };
            unsafe { value::<ASCII, O>(child, bytes, remaining, key_cache) }?;
        }
        bytes.push(b']');
        Some(())
    } else if kind == addr_of_mut!(ffi::PyDict_Type) {
        unsafe { dictionary::<ASCII, O>(obj, bytes, remaining, key_cache, |_, child| child) }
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

unsafe fn dictionary<const ASCII: bool, O: JsonOutput>(
    obj: *mut ffi::PyObject,
    bytes: &mut O,
    depth: usize,
    key_cache: &mut KeyCache,
    map_child: impl Fn(*mut ffi::PyObject, *mut ffi::PyObject) -> *mut ffi::PyObject,
) -> Option<()> {
    bytes.push(b'{');
    let mut position = 0;
    let mut key = null_mut();
    let mut child = null_mut();
    let mut first = true;
    while unsafe { ffi::PyDict_Next(obj, &mut position, &mut key, &mut child) } != 0 {
        if !first {
            bytes.push(b',');
            if O::SPACED {
                bytes.push(b' ');
            }
        }
        first = false;
        let kind = unsafe { ffi::Py_TYPE(key) };
        if kind == addr_of_mut!(ffi::PyUnicode_Type) {
            unsafe { quote_key::<ASCII, O>(key, bytes, key_cache) }?;
        } else if kind == addr_of_mut!(ffi::PyLong_Type)
            || kind == addr_of_mut!(ffi::PyFloat_Type)
            || kind == addr_of_mut!(ffi::PyBool_Type)
            || key == unsafe { ffi::Py_None() }
        {
            bytes.push(b'"');
            unsafe { value::<ASCII, O>(key, bytes, depth, key_cache) }?;
            bytes.push(b'"');
        } else {
            return None;
        }
        bytes.push(b':');
        if O::SPACED {
            bytes.push(b' ');
        }
        unsafe { value::<ASCII, O>(map_child(key, child), bytes, depth, key_cache) }?;
    }
    bytes.push(b'}');
    Some(())
}

unsafe fn integer<O: JsonOutput>(obj: *mut ffi::PyObject, bytes: &mut O) -> Option<()> {
    let mut overflow = 0;
    let number = unsafe { ffi::PyLong_AsLongLongAndOverflow(obj, &mut overflow) };
    if overflow != 0 {
        return None;
    }
    if (0..=9).contains(&number) {
        bytes.push(b'0' + number as u8);
        Some(())
    } else {
        bytes.write_integer(number)
    }
}

unsafe fn float<O: JsonOutput>(obj: *mut ffi::PyObject, bytes: &mut O) -> Option<()> {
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

unsafe fn quote_key<const ASCII: bool, O: JsonOutput>(
    obj: *mut ffi::PyObject, bytes: &mut O, cache: &mut KeyCache,
) -> Option<()> {
    // Card rows reuse the same Python string keys. Cache offsets rather than
    // pointers into bytes, since the output can reallocate during this packet.
    let address = obj as usize;
    let slot = ((address >> 4) ^ (address >> 13)) & (KEY_CACHE_SLOTS - 1);
    let (key, start, end) = cache[slot];
    if key == obj {
        let len = (end - start) as usize;
        if len >= OUTPUT_LIMIT.saturating_sub(bytes.len()) {
            return None;
        }
        bytes.repeat_key(start as usize, end as usize);
    } else {
        let start = bytes.len();
        unsafe { quote::<ASCII, O>(obj, bytes) }?;
        let end = bytes.len();
        if end - start <= MAX_CACHED_KEY_BYTES {
            // The packet's size bound keeps both offsets within u32.
            cache[slot] = (obj, start as u32, end as u32);
        }
    }
    Some(())
}

unsafe fn quote<const ASCII: bool, O: JsonOutput>(
    obj: *mut ffi::PyObject, bytes: &mut O,
) -> Option<()> {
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
    if text.iter().all(|&byte| {
        byte >= 32 && (!ASCII || byte < 127) && byte != b'"' && byte != b'\\'
    }) {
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
                character if !ASCII && character >= ' ' => {
                    bytes.extend_from_slice(character.encode_utf8(&mut [0; 4]).as_bytes());
                }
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
