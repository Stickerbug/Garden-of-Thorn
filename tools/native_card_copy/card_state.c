#define PY_SSIZE_T_CLEAN
#include <Python.h>

static int is_atom(PyObject *value)
{
    PyTypeObject *kind = Py_TYPE(value);
    return kind == &PyUnicode_Type || kind == &PyBytes_Type ||
           kind == &PyLong_Type || kind == &PyFloat_Type ||
           kind == &PyBool_Type || value == Py_None;
}

static int is_scalar_dict(PyObject *value)
{
    Py_ssize_t position = 0;
    PyObject *key, *entry;
    while (PyDict_Next(value, &position, &key, &entry)) {
        if (!PyUnicode_CheckExact(key) || !is_atom(entry)) return 0;
    }
    return 1;
}

static PyObject *memo_or_self(PyObject *memo, PyObject *value)
{
    PyObject *key = PyLong_FromVoidPtr(value);
    if (!key) return NULL;
    PyObject *replacement = PyDict_GetItemWithError(memo, key);
    Py_XINCREF(replacement);
    Py_DECREF(key);
    if (replacement) return replacement;
    return PyErr_Occurred() ? NULL : Py_NewRef(value);
}

static int keep_alive(PyObject *memo, PyObject *value)
{
    PyObject *key = PyLong_FromVoidPtr(memo);
    PyObject *list = PyList_New(0);
    if (!key || !list) {
        Py_XDECREF(key);
        Py_XDECREF(list);
        return -1;
    }
    PyObject *bucket = PyDict_SetDefault(memo, key, list);
    Py_XINCREF(bucket);
    Py_DECREF(key);
    Py_DECREF(list);
    if (!bucket) return -1;
    PyObject *call = PyObject_CallMethod(bucket, "append", "O", value);
    Py_DECREF(bucket);
    if (!call) return -1;
    Py_DECREF(call);
    return 0;
}

static PyObject *copy_empty(PyObject *memo, PyObject *value)
{
    PyObject *key = PyLong_FromVoidPtr(value);
    if (!key) return NULL;
    int present = PyDict_Contains(memo, key);
    if (present < 0) goto error;
    if (!present) {
        PyObject *fresh = PyDict_CheckExact(value) ? PyDict_New() : PySet_New(NULL);
        if (!fresh) goto error;
        int written = PyDict_SetItem(memo, key, fresh);
        Py_DECREF(fresh);
        if (written < 0 || keep_alive(memo, value) < 0) goto error;
    }
    PyObject *copied = PyObject_GetItem(memo, key);
    Py_DECREF(key);
    return copied;

error:
    Py_DECREF(key);
    return NULL;
}

static PyObject *deepcopy(PyObject *copy_module, PyObject *value, PyObject *memo)
{
    return PyObject_CallMethod(copy_module, "deepcopy", "OO", value, memo);
}

static int has_set_reducer(PyObject *copyreg)
{
    PyObject *reducers = PyObject_GetAttrString(copyreg, "dispatch_table");
    if (reducers == NULL) return -1;
    int registered = PySequence_Contains(reducers, (PyObject *) &PySet_Type);
    Py_DECREF(reducers);
    return registered;
}

static PyObject *copy_value(PyObject *value, PyObject *memo, PyObject *copy, PyObject *copyreg)
{
    if (is_atom(value)) return memo_or_self(memo, value);
    if (PyDict_CheckExact(value) && PyDict_GET_SIZE(value) == 0)
        return copy_empty(memo, value);
    if (PySet_CheckExact(value)) {
        int registered = has_set_reducer(copyreg);
        if (registered < 0) return NULL;
        if (!registered && PySet_GET_SIZE(value) == 0)
            return copy_empty(memo, value);
    }
    return deepcopy(copy, value, memo);
}

static PyObject *copy_attributes(PyObject *module, PyObject *args)
{
    (void) module;
    PyObject *source, *state, *memo, *copy, *copyreg;
    if (!PyArg_ParseTuple(args, "O!O!O!OO", &PyDict_Type, &source, &PyDict_Type, &state,
                          &PyDict_Type, &memo, &copy, &copyreg)) return NULL;
    PyObject *reducers = PyObject_GetAttrString(copyreg, "dispatch_table");
    if (reducers == NULL) return NULL;
    int plain_reducers = PyDict_CheckExact(reducers);
    int registered = plain_reducers ? PyDict_Contains(reducers, (PyObject *) &PySet_Type) : 0;
    Py_DECREF(reducers);
    if (registered < 0) return NULL;
    if (!plain_reducers || registered) Py_RETURN_FALSE;

    /* A declined shape must leave the already published state untouched. */
    Py_ssize_t position = 0;
    PyObject *attr, *entry;
    while (PyDict_Next(source, &position, &attr, &entry)) {
        if (!PyUnicode_CheckExact(attr)) Py_RETURN_FALSE;
        if (is_atom(entry)) continue;
        if (PyDict_CheckExact(entry) &&
            (PyDict_GET_SIZE(entry) == 0 || is_scalar_dict(entry))) continue;
        if (PySet_CheckExact(entry) && PySet_GET_SIZE(entry) == 0) continue;
        Py_RETURN_FALSE;
    }

    PyObject *items = PyObject_CallMethod(source, "items", NULL);
    if (!items) return NULL;
    PyObject *iterator = PyObject_GetIter(items);
    Py_DECREF(items);
    if (!iterator) return NULL;
    PyObject *pair;
    while ((pair = PyIter_Next(iterator))) {
        PyObject *key = PyTuple_GET_ITEM(pair, 0);
        PyObject *value = PyTuple_GET_ITEM(pair, 1);
        /* Lookup and allocation can run hooks. Read each field and reducer at use time. */
        PyObject *copied_value = copy_value(value, memo, copy, copyreg);
        PyObject *copied_key = copied_value
            ? (PyUnicode_CheckExact(key) ? memo_or_self(memo, key) : deepcopy(copy, key, memo))
            : NULL;
        int written = copied_key ? PyDict_SetItem(state, copied_key, copied_value) : -1;
        Py_XDECREF(copied_key);
        Py_XDECREF(copied_value);
        Py_DECREF(pair);
        if (written < 0) break;
    }
    Py_DECREF(iterator);
    if (PyErr_Occurred()) return NULL;
    Py_RETURN_TRUE;
}

static PyMethodDef methods[] = {
    {"copy_attributes", copy_attributes, METH_VARARGS, "Fill one ordered card attribute dictionary."},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "_gtn_card_copy_native", NULL, -1, methods,
    NULL, NULL, NULL, NULL
};

PyMODINIT_FUNC PyInit__gtn_card_copy_native(void)
{
    PyObject *extension = PyModule_Create(&module);
    if (extension != NULL && PyModule_AddIntConstant(extension, "ABI_VERSION", 1) < 0) {
        Py_DECREF(extension);
        return NULL;
    }
    return extension;
}
