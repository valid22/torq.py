// Sample-counter shred queue.
// Python calls spork, pop, and yield_dur. This file does not call back into
// Python, does not sleep, and does not open an audio device.

#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <cstdint>
#include <new>
#include <vector>

struct Shred {
    int id;
    long long wake;
    int tail;          // 0: ordered by creation index; 1: zero-yield tail
    long long order;
};

struct VM {
    PyObject_HEAD
    long long now;
    int next_index;
    long long append_seq;
    std::vector<Shred>* queue;
};

static void schedule_normal(VM* vm, int id, long long wake) {
    Shred shred{id, wake, 0, id};
    auto& q = *vm->queue;
    auto start = q.begin();
    while (start != q.end() && start->wake < wake) {
        ++start;
    }
    auto end = start;
    while (end != q.end() && end->wake == wake) {
        ++end;
    }
    auto pos = start;
    while (pos != end && pos->tail == 0 && pos->order < shred.order) {
        ++pos;
    }
    q.insert(pos, shred);
}

static void schedule_zero(VM* vm, int id) {
    Shred shred{id, vm->now, 1, vm->append_seq++};
    auto& q = *vm->queue;
    auto end = q.begin();
    while (end != q.end() && end->wake < vm->now) {
        ++end;
    }
    while (end != q.end() && end->wake == vm->now) {
        ++end;
    }
    q.insert(end, shred);
}

static void vm_dealloc(VM* self) {
    delete self->queue;
    self->queue = nullptr;
    Py_TYPE(self)->tp_free(self);
}

static PyObject* vm_new(PyTypeObject* type, PyObject* args, PyObject* kw) {
    if (PyTuple_GET_SIZE(args) != 0 || (kw != nullptr && PyDict_Size(kw) != 0)) {
        PyErr_SetString(PyExc_TypeError, "VM takes no arguments");
        return nullptr;
    }
    auto* self = reinterpret_cast<VM*>(type->tp_alloc(type, 0));
    if (self == nullptr) {
        return nullptr;
    }
    self->queue = nullptr;
    self->now = 0;
    self->next_index = 0;
    self->append_seq = 0;
    try {
        self->queue = new std::vector<Shred>();
    } catch (const std::bad_alloc&) {
        Py_DECREF(self);
        PyErr_NoMemory();
        return nullptr;
    }
    return reinterpret_cast<PyObject*>(self);
}

static PyObject* vm_spork(VM* self, PyObject* /*ignored*/) {
    try {
        int id = self->next_index++;
        schedule_normal(self, id, self->now);
        return PyLong_FromLong(id);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* vm_now(VM* self, PyObject* /*ignored*/) {
    return PyLong_FromLongLong(self->now);
}

static PyObject* vm_pop(VM* self, PyObject* args) {
    const Py_ssize_t nargs = PyTuple_GET_SIZE(args);
    bool limited = false;
    long long until = 0;
    if (nargs == 1) {
        limited = true;
        until = PyLong_AsLongLong(PyTuple_GET_ITEM(args, 0));
        if (PyErr_Occurred()) {
            return nullptr;
        }
        if (until < self->now) {
            PyErr_SetString(PyExc_ValueError, "cannot advance by a negative duration");
            return nullptr;
        }
    } else if (nargs != 0) {
        PyErr_SetString(PyExc_TypeError, "pop expects zero arguments or an until sample");
        return nullptr;
    }

    try {
        auto& q = *self->queue;
        if (!q.empty()) {
            const Shred& next = q.front();
            if (!limited || next.wake <= until) {
                Shred shred = next;
                q.erase(q.begin());
                self->now = shred.wake;
                return Py_BuildValue("(iL)", shred.id, self->now);
            }
        }
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }

    if (limited && self->now < until) {
        self->now = until;
    }
    Py_RETURN_NONE;
}

static PyObject* vm_yield_dur(VM* self, PyObject* args) {
    int id = 0;
    long long dur = 0;
    if (!PyArg_ParseTuple(args, "iL", &id, &dur)) {
        return nullptr;
    }
    if (id < 0) {
        PyErr_SetString(PyExc_ValueError, "cannot yield for an unknown shred");
        return nullptr;
    }
    if (dur < 0) {
        PyErr_SetString(PyExc_ValueError, "cannot advance by a negative duration");
        return nullptr;
    }
    if (dur > 0 && self->now > (INT64_MAX - dur)) {
        PyErr_SetString(PyExc_OverflowError, "cannot advance past the sample counter limit");
        return nullptr;
    }
    try {
        if (dur == 0) {
            schedule_zero(self, id);
        } else {
            schedule_normal(self, id, self->now + dur);
        }
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
    Py_RETURN_NONE;
}

static PyMethodDef vm_methods[] = {
    {"spork", reinterpret_cast<PyCFunction>(vm_spork), METH_NOARGS,
     "Schedule a new shred at now. Returns its creation id."},
    {"pop", reinterpret_cast<PyCFunction>(vm_pop), METH_VARARGS,
     "Pop the next shred as (id, now_samples), or None if none is due."},
    {"yield_dur", reinterpret_cast<PyCFunction>(vm_yield_dur), METH_VARARGS,
     "Reschedule shred id after dur samples. Zero goes behind shreds already waiting."},
    {"now_samples", reinterpret_cast<PyCFunction>(vm_now), METH_NOARGS,
     "Current now, in samples."},
    {nullptr, nullptr, 0, nullptr},
};

static PyTypeObject VMType = {
    PyVarObject_HEAD_INIT(nullptr, 0)
};

static PyModuleDef moduledef = {
    PyModuleDef_HEAD_INIT,
    "_vm",
    "Sample-counter shred queue. Python calls in; this module does not call back.",
    -1,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

PyMODINIT_FUNC PyInit__vm(void) {
    VMType.tp_name = "torque._vm.VM";
    VMType.tp_basicsize = sizeof(VM);
    VMType.tp_dealloc = reinterpret_cast<destructor>(vm_dealloc);
    VMType.tp_flags = Py_TPFLAGS_DEFAULT;
    VMType.tp_new = vm_new;
    VMType.tp_methods = vm_methods;
    if (PyType_Ready(&VMType) < 0) {
        return nullptr;
    }
    PyObject* module = PyModule_Create(&moduledef);
    if (module == nullptr) {
        return nullptr;
    }
    Py_INCREF(&VMType);
    if (PyModule_AddObject(module, "VM", reinterpret_cast<PyObject*>(&VMType)) < 0) {
        Py_DECREF(&VMType);
        Py_DECREF(module);
        return nullptr;
    }
    return module;
}
