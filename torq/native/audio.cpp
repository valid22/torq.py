// Sample-accurate UGen graph (mono or stereo).
// Offline render + optional PortAudio blocking live output.
// STK instruments tick inside our graph on Torque's sample clock.
// Does not call back into Python from the audio path.

#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <portaudio.h>

#include "BeeThree.h"
#include "BlowBotl.h"
#include "Brass.h"
#include "Chorus.h"
#include "Clarinet.h"
#include "JCRev.h"
#include "ModalBar.h"
#include "NRev.h"
#include "PRCRev.h"
#include "Plucked.h"
#include "Rhodey.h"
#include "Saxofony.h"
#include "Stk.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <new>
#include <string>
#include <vector>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

enum Kind : int {
    KIND_SINOSC = 1,
    KIND_TRIOSC = 2,
    KIND_SAWOSC = 3,
    KIND_SQROSC = 4,
    KIND_NOISE = 5,
    KIND_GAIN = 6,
    KIND_ADSR = 7,
    KIND_LPF = 8,
    KIND_HPF = 9,
    KIND_DELAY = 10,
    KIND_PAN = 11,
    KIND_DAC = 12,
    KIND_BLACKHOLE = 13,
    KIND_CLARINET = 14,
    KIND_BLOWBOTL = 15,
    KIND_PLUCKED = 16,
    KIND_BRASS = 17,
    KIND_SAXOFONY = 18,
    KIND_NREV = 19,
    KIND_CHORUS = 20,
    KIND_JCREV = 21,
    KIND_PRCREV = 22,
    KIND_RHODEY = 23,
    KIND_BEETHREE = 24,
    KIND_MODALBAR = 25,
};

enum EnvState : int {
    ENV_IDLE = 0,
    ENV_ATTACK = 1,
    ENV_DECAY = 2,
    ENV_SUSTAIN = 3,
    ENV_RELEASE = 4,
};

struct Frame {
    float l;
    float r;
};

struct Node {
    int kind;
    double freq;
    double gain;
    double phase;
    double width;
    double a, d, s, r;
    double env_level;
    double release_from;
    int env_state;
    uint32_t rng;
    double filt_z_l;
    double filt_z_r;
    double pan;            // -1 left .. +1 right
    double delay_time;
    double mix;
    double feedback;
    int delay_max;
    int delay_pos;
    std::vector<float>* delay_l;
    std::vector<float>* delay_r;
    stk::Instrmnt* instrument;  // owned; STK instrument sources
    stk::Effect* effect;        // owned; STK NRev / JCRev / PRCRev / Chorus
    std::vector<int> inputs;
    long long stamp;
    Frame last;
};

struct Engine {
    PyObject_HEAD
    int sample_rate;
    int channels;          // 1 or 2
    long long now;
    long long stamp;
    int dac_id;
    int blackhole_id;
    std::vector<Node>* nodes;
    PaStream* stream;
    int pa_ready;
};

static bool is_osc(int kind) {
    return kind == KIND_SINOSC || kind == KIND_TRIOSC || kind == KIND_SAWOSC || kind == KIND_SQROSC;
}
static bool is_stk_instrument(int kind) {
    return kind == KIND_CLARINET || kind == KIND_BLOWBOTL || kind == KIND_PLUCKED
        || kind == KIND_BRASS || kind == KIND_SAXOFONY
        || kind == KIND_RHODEY || kind == KIND_BEETHREE || kind == KIND_MODALBAR;
}

// Rhodey/BeeThree load sinewave.raw + fwavblnk.raw via STK FileLoop;
// ModalBar loads marmstk1.raw via FileWvIn.
// Point STK at the vendored rawwaves next to the torq package.
static bool ensure_stk_rawwave_path() {
    static bool done = false;
    if (done) {
        return true;
    }
    PyObject* torq = PyImport_ImportModule("torq");
    if (torq == nullptr) {
        return false;
    }
    PyObject* file_obj = PyObject_GetAttrString(torq, "__file__");
    Py_DECREF(torq);
    if (file_obj == nullptr) {
        return false;
    }
    const char* file_c = PyUnicode_AsUTF8(file_obj);
    if (file_c == nullptr) {
        Py_DECREF(file_obj);
        return false;
    }
    std::string path(file_c);
    Py_DECREF(file_obj);
    const auto slash = path.find_last_of("/\\");
    if (slash == std::string::npos) {
        PyErr_SetString(PyExc_RuntimeError, "cannot resolve torq package path for STK rawwaves");
        return false;
    }
    std::string raw = path.substr(0, slash + 1) + "native/stk/rawwaves";
    stk::Stk::setRawwavePath(raw);
    done = true;
    return true;
}
static bool is_stk_effect(int kind) {
    return kind == KIND_NREV || kind == KIND_JCREV || kind == KIND_PRCREV
        || kind == KIND_CHORUS;
}
static bool is_stk_reverb(int kind) {
    return kind == KIND_NREV || kind == KIND_JCREV || kind == KIND_PRCREV;
}
static bool is_source(int kind) {
    return is_osc(kind) || kind == KIND_NOISE || is_stk_instrument(kind);
}

static void advance_phase(Node& n, int sample_rate) {
    n.phase += n.freq / static_cast<double>(sample_rate);
    if (n.phase >= 1.0) {
        n.phase = std::fmod(n.phase, 1.0);
    }
    if (n.phase < 0.0) {
        n.phase = 0.0;
    }
}

static float osc_sample(Node& n) {
    if (n.kind == KIND_SINOSC) {
        return static_cast<float>(std::sin(2.0 * M_PI * n.phase));
    }
    if (n.kind == KIND_SAWOSC) {
        return static_cast<float>(2.0 * n.phase - 1.0);
    }
    if (n.kind == KIND_TRIOSC) {
        if (n.phase < 0.5) {
            return static_cast<float>(4.0 * n.phase - 1.0);
        }
        return static_cast<float>(3.0 - 4.0 * n.phase);
    }
    return n.phase < n.width ? 1.0f : -1.0f;
}

static void advance_adsr(Node& n, int sample_rate) {
    const double sr = static_cast<double>(sample_rate);
    if (n.env_state == ENV_ATTACK) {
        const double step = (n.a > 0.0) ? (1.0 / (n.a * sr)) : 1.0;
        n.env_level += step;
        if (n.env_level >= 1.0) {
            n.env_level = 1.0;
            n.env_state = ENV_DECAY;
        }
    } else if (n.env_state == ENV_DECAY) {
        const double distance = 1.0 - n.s;
        const double step = (n.d > 0.0) ? (distance / (n.d * sr)) : distance;
        n.env_level -= step;
        if (n.env_level <= n.s) {
            n.env_level = n.s;
            n.env_state = ENV_SUSTAIN;
        }
    } else if (n.env_state == ENV_RELEASE) {
        const double step = (n.r > 0.0) ? (n.release_from / (n.r * sr)) : n.release_from;
        n.env_level -= step;
        if (n.env_level <= 0.0) {
            n.env_level = 0.0;
            n.env_state = ENV_IDLE;
        }
    }
}

static Frame pull(Engine* eng, int id);

static Frame sum_inputs(Engine* eng, Node& n) {
    Frame sum{0.0f, 0.0f};
    for (int src : n.inputs) {
        Frame f = pull(eng, src);
        sum.l += f.l;
        sum.r += f.r;
    }
    return sum;
}

static Frame pull(Engine* eng, int id) {
    Node& n = (*eng->nodes)[id];
    if (n.stamp == eng->stamp) {
        return n.last;
    }
    n.stamp = eng->stamp;
    Frame value{0.0f, 0.0f};
    const double sr = static_cast<double>(eng->sample_rate);

    if (is_osc(n.kind)) {
        const float s = osc_sample(n);
        advance_phase(n, eng->sample_rate);
        value = {s, s};
    } else if (n.kind == KIND_NOISE) {
        n.rng = n.rng * 1664525u + 1013904223u;
        const float s = (static_cast<float>(n.rng) / 4294967295.0f) * 2.0f - 1.0f;
        value = {s, s};
    } else if (n.kind == KIND_GAIN) {
        Frame sum = sum_inputs(eng, n);
        value = {static_cast<float>(sum.l * n.gain), static_cast<float>(sum.r * n.gain)};
    } else if (n.kind == KIND_ADSR) {
        Frame sum = sum_inputs(eng, n);
        advance_adsr(n, eng->sample_rate);
        value = {
            static_cast<float>(sum.l * n.env_level),
            static_cast<float>(sum.r * n.env_level),
        };
    } else if (n.kind == KIND_LPF || n.kind == KIND_HPF) {
        Frame x = sum_inputs(eng, n);
        const double fc = std::max(1.0, std::min(n.freq, sr * 0.49));
        const double a = std::exp(-2.0 * M_PI * fc / sr);
        n.filt_z_l = (1.0 - a) * x.l + a * n.filt_z_l;
        n.filt_z_r = (1.0 - a) * x.r + a * n.filt_z_r;
        if (n.kind == KIND_LPF) {
            value = {static_cast<float>(n.filt_z_l), static_cast<float>(n.filt_z_r)};
        } else {
            value = {
                static_cast<float>(x.l - n.filt_z_l),
                static_cast<float>(x.r - n.filt_z_r),
            };
        }
    } else if (n.kind == KIND_DELAY) {
        Frame x = sum_inputs(eng, n);
        if (n.delay_l == nullptr || n.delay_max <= 0) {
            value = x;
        } else {
            int delay_samps = static_cast<int>(n.delay_time * sr + 0.5);
            if (delay_samps < 1) {
                delay_samps = 1;
            }
            if (delay_samps >= n.delay_max) {
                delay_samps = n.delay_max - 1;
            }
            int read_pos = n.delay_pos - delay_samps;
            while (read_pos < 0) {
                read_pos += n.delay_max;
            }
            const float dl = (*n.delay_l)[read_pos];
            const float dr = (*n.delay_r)[read_pos];
            const float fb = static_cast<float>(n.feedback);
            (*n.delay_l)[n.delay_pos] = x.l + dl * fb;
            (*n.delay_r)[n.delay_pos] = x.r + dr * fb;
            n.delay_pos = (n.delay_pos + 1) % n.delay_max;
            const double wet = n.mix;
            value = {
                static_cast<float>((1.0 - wet) * x.l + wet * dl),
                static_cast<float>((1.0 - wet) * x.r + wet * dr),
            };
        }
    } else if (n.kind == KIND_PAN) {
        Frame x = sum_inputs(eng, n);
        const float mono = 0.5f * (x.l + x.r);
        const double p = std::max(-1.0, std::min(1.0, n.pan));
        const double angle = (p + 1.0) * (M_PI * 0.25);
        value = {
            static_cast<float>(mono * std::cos(angle)),
            static_cast<float>(mono * std::sin(angle)),
        };
    } else if (is_stk_instrument(n.kind)) {
        // Torque owns the sample clock; STK units tick once per our sample.
        float s = 0.0f;
        if (n.instrument != nullptr) {
            s = static_cast<float>(n.instrument->tick());
        }
        value = {s, s};
    } else if (is_stk_effect(n.kind)) {
        // STK effects: mono in → stereo out, still on Torque's sample clock.
        Frame x = sum_inputs(eng, n);
        const float mono = 0.5f * (x.l + x.r);
        float left = mono;
        float right = mono;
        if (n.effect != nullptr) {
            if (n.kind == KIND_NREV) {
                auto* rev = static_cast<stk::NRev*>(n.effect);
                left = static_cast<float>(rev->tick(mono, 0));
                right = static_cast<float>(rev->lastOut(1));
            } else if (n.kind == KIND_JCREV) {
                // Use lastOut for both channels so mix=0 stays dry-balanced
                // (STK's tick() return scales only the selected channel by 0.7).
                auto* rev = static_cast<stk::JCRev*>(n.effect);
                rev->tick(mono, 0);
                left = static_cast<float>(rev->lastOut(0));
                right = static_cast<float>(rev->lastOut(1));
            } else if (n.kind == KIND_PRCREV) {
                auto* rev = static_cast<stk::PRCRev*>(n.effect);
                left = static_cast<float>(rev->tick(mono, 0));
                right = static_cast<float>(rev->lastOut(1));
            } else {
                auto* chorus = static_cast<stk::Chorus*>(n.effect);
                left = static_cast<float>(chorus->tick(mono, 0));
                right = static_cast<float>(chorus->lastOut(1));
            }
        }
        value = {left, right};
    } else if (n.kind == KIND_DAC || n.kind == KIND_BLACKHOLE) {
        value = sum_inputs(eng, n);
    }

    n.last = value;
    return value;
}

static void free_node_buffers(Node& n) {
    delete n.delay_l;
    delete n.delay_r;
    n.delay_l = nullptr;
    n.delay_r = nullptr;
    delete n.instrument;
    n.instrument = nullptr;
    delete n.effect;
    n.effect = nullptr;
}

static void engine_close_stream(Engine* self) {
    if (self->stream != nullptr) {
        Pa_StopStream(self->stream);
        Pa_CloseStream(self->stream);
        self->stream = nullptr;
    }
}

static void engine_dealloc(Engine* self) {
    engine_close_stream(self);
    if (self->pa_ready) {
        Pa_Terminate();
        self->pa_ready = 0;
    }
    if (self->nodes != nullptr) {
        for (Node& n : *self->nodes) {
            free_node_buffers(n);
        }
    }
    delete self->nodes;
    self->nodes = nullptr;
    Py_TYPE(self)->tp_free(self);
}

static int add_node(Engine* self, int kind) {
    Node node{};
    node.kind = kind;
    node.freq = 440.0;
    node.gain = 1.0;
    node.phase = 0.0;
    node.width = 0.5;
    node.a = 0.01;
    node.d = 0.1;
    node.s = 0.5;
    node.r = 0.2;
    node.env_level = 0.0;
    node.release_from = 0.0;
    node.env_state = ENV_IDLE;
    node.rng = 0xC0FFEEu ^ static_cast<uint32_t>(self->nodes->size() * 0x9E3779B9u);
    node.filt_z_l = 0.0;
    node.filt_z_r = 0.0;
    node.pan = 0.0;
    node.delay_time = 0.25;
    node.mix = 0.3;
    node.feedback = 0.0;
    node.delay_max = 0;
    node.delay_pos = 0;
    node.delay_l = nullptr;
    node.delay_r = nullptr;
    node.instrument = nullptr;
    node.effect = nullptr;
    node.stamp = -1;
    node.last = {0.0f, 0.0f};
    const int id = static_cast<int>(self->nodes->size());
    self->nodes->push_back(std::move(node));
    return id;
}

static PyObject* engine_new(PyTypeObject* type, PyObject* args, PyObject* kw) {
    int sample_rate = 48000;
    int channels = 1;
    static const char* keywords[] = {"sample_rate", "channels", nullptr};
    if (!PyArg_ParseTupleAndKeywords(
            args, kw, "|ii", const_cast<char**>(keywords), &sample_rate, &channels)) {
        return nullptr;
    }
    if (sample_rate <= 0) {
        PyErr_SetString(PyExc_ValueError, "sample rate must be a positive integer");
        return nullptr;
    }
    if (channels != 1 && channels != 2) {
        PyErr_SetString(PyExc_ValueError, "channels must be 1 or 2");
        return nullptr;
    }
    auto* self = reinterpret_cast<Engine*>(type->tp_alloc(type, 0));
    if (self == nullptr) {
        return nullptr;
    }
    self->nodes = nullptr;
    self->sample_rate = sample_rate;
    self->channels = channels;
    self->now = 0;
    self->stamp = 0;
    self->dac_id = -1;
    self->blackhole_id = -1;
    self->stream = nullptr;
    self->pa_ready = 0;
    // STK sample rate is process-global; Torque engines should share one rate.
    stk::Stk::setSampleRate(static_cast<stk::StkFloat>(sample_rate));
    stk::Stk::showWarnings(false);
    stk::Stk::printErrors(false);
    try {
        self->nodes = new std::vector<Node>();
        self->dac_id = add_node(self, KIND_DAC);
        self->blackhole_id = add_node(self, KIND_BLACKHOLE);
    } catch (const std::bad_alloc&) {
        Py_DECREF(self);
        PyErr_NoMemory();
        return nullptr;
    }
    return reinterpret_cast<PyObject*>(self);
}

static bool valid_id(Engine* self, int id) {
    return id >= 0 && id < static_cast<int>(self->nodes->size());
}

static PyObject* engine_sample_rate(Engine* self, PyObject*) {
    return PyLong_FromLong(self->sample_rate);
}
static PyObject* engine_channels(Engine* self, PyObject*) {
    return PyLong_FromLong(self->channels);
}
static PyObject* engine_now(Engine* self, PyObject*) {
    return PyLong_FromLongLong(self->now);
}
static PyObject* engine_dac_id(Engine* self, PyObject*) {
    return PyLong_FromLong(self->dac_id);
}
static PyObject* engine_blackhole_id(Engine* self, PyObject*) {
    return PyLong_FromLong(self->blackhole_id);
}

static PyObject* make_osc(Engine* self, int kind, PyObject* args) {
    double freq = 440.0;
    if (!PyArg_ParseTuple(args, "|d", &freq)) {
        return nullptr;
    }
    try {
        const int id = add_node(self, kind);
        (*self->nodes)[id].freq = freq;
        return PyLong_FromLong(id);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_sinosc(Engine* self, PyObject* args) { return make_osc(self, KIND_SINOSC, args); }
static PyObject* engine_triosc(Engine* self, PyObject* args) { return make_osc(self, KIND_TRIOSC, args); }
static PyObject* engine_sawosc(Engine* self, PyObject* args) { return make_osc(self, KIND_SAWOSC, args); }
static PyObject* engine_sqrosc(Engine* self, PyObject* args) { return make_osc(self, KIND_SQROSC, args); }

static PyObject* engine_noise(Engine* self, PyObject*) {
    try {
        return PyLong_FromLong(add_node(self, KIND_NOISE));
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_gain(Engine* self, PyObject* args) {
    double gain = 1.0;
    if (!PyArg_ParseTuple(args, "|d", &gain)) {
        return nullptr;
    }
    try {
        const int id = add_node(self, KIND_GAIN);
        (*self->nodes)[id].gain = gain;
        return PyLong_FromLong(id);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_adsr(Engine* self, PyObject* args) {
    double a = 0.01, d = 0.1, s = 0.5, r = 0.2;
    if (!PyArg_ParseTuple(args, "|dddd", &a, &d, &s, &r)) {
        return nullptr;
    }
    if (a < 0 || d < 0 || r < 0 || s < 0 || s > 1) {
        PyErr_SetString(PyExc_ValueError, "ADSR times must be >= 0 and sustain in [0, 1]");
        return nullptr;
    }
    try {
        const int id = add_node(self, KIND_ADSR);
        Node& n = (*self->nodes)[id];
        n.a = a;
        n.d = d;
        n.s = s;
        n.r = r;
        return PyLong_FromLong(id);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* make_filter(Engine* self, int kind, PyObject* args) {
    double freq = 1000.0;
    if (!PyArg_ParseTuple(args, "|d", &freq)) {
        return nullptr;
    }
    if (freq <= 0) {
        PyErr_SetString(PyExc_ValueError, "filter frequency must be positive");
        return nullptr;
    }
    try {
        const int id = add_node(self, kind);
        (*self->nodes)[id].freq = freq;
        return PyLong_FromLong(id);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_lpf(Engine* self, PyObject* args) { return make_filter(self, KIND_LPF, args); }
static PyObject* engine_hpf(Engine* self, PyObject* args) { return make_filter(self, KIND_HPF, args); }

static PyObject* make_stk_instrument(Engine* self, int kind, PyObject* args) {
    double freq = 220.0;
    if (!PyArg_ParseTuple(args, "|d", &freq)) {
        return nullptr;
    }
    if (freq <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "instrument frequency must be positive");
        return nullptr;
    }
    // Ensure STK's global rate matches this engine before constructing delay lines.
    stk::Stk::setSampleRate(static_cast<stk::StkFloat>(self->sample_rate));
    if ((kind == KIND_RHODEY || kind == KIND_BEETHREE || kind == KIND_MODALBAR)
        && !ensure_stk_rawwave_path()) {
        return nullptr;
    }
    try {
        const int id = add_node(self, kind);
        Node& n = (*self->nodes)[id];
        n.freq = freq;
        n.gain = 0.5;
        const double lowest = 20.0;
        if (kind == KIND_CLARINET) {
            n.instrument = new stk::Clarinet(lowest);
        } else if (kind == KIND_BLOWBOTL) {
            n.instrument = new stk::BlowBotl();
        } else if (kind == KIND_PLUCKED) {
            n.instrument = new stk::Plucked(lowest);
        } else if (kind == KIND_BRASS) {
            n.instrument = new stk::Brass(lowest);
        } else if (kind == KIND_SAXOFONY) {
            n.instrument = new stk::Saxofony(lowest);
        } else if (kind == KIND_RHODEY) {
            n.instrument = new stk::Rhodey();
        } else if (kind == KIND_BEETHREE) {
            n.instrument = new stk::BeeThree();
        } else if (kind == KIND_MODALBAR) {
            n.instrument = new stk::ModalBar();
        }
        if (n.instrument == nullptr) {
            PyErr_SetString(PyExc_RuntimeError, "failed to create STK instrument");
            return nullptr;
        }
        n.instrument->setFrequency(freq);
        n.instrument->clear();
        return PyLong_FromLong(id);
    } catch (const stk::StkError& err) {
        PyErr_SetString(PyExc_RuntimeError, err.what());
        return nullptr;
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_clarinet(Engine* self, PyObject* args) {
    return make_stk_instrument(self, KIND_CLARINET, args);
}
static PyObject* engine_blowbotl(Engine* self, PyObject* args) {
    return make_stk_instrument(self, KIND_BLOWBOTL, args);
}
static PyObject* engine_plucked(Engine* self, PyObject* args) {
    return make_stk_instrument(self, KIND_PLUCKED, args);
}
static PyObject* engine_brass(Engine* self, PyObject* args) {
    return make_stk_instrument(self, KIND_BRASS, args);
}
static PyObject* engine_saxofony(Engine* self, PyObject* args) {
    return make_stk_instrument(self, KIND_SAXOFONY, args);
}
static PyObject* engine_rhodey(Engine* self, PyObject* args) {
    return make_stk_instrument(self, KIND_RHODEY, args);
}
static PyObject* engine_beethree(Engine* self, PyObject* args) {
    return make_stk_instrument(self, KIND_BEETHREE, args);
}
static PyObject* engine_modalbar(Engine* self, PyObject* args) {
    return make_stk_instrument(self, KIND_MODALBAR, args);
}

static PyObject* engine_nrev(Engine* self, PyObject* args) {
    double t60 = 1.0;
    double mix = 0.5;
    if (!PyArg_ParseTuple(args, "|dd", &t60, &mix)) {
        return nullptr;
    }
    if (t60 <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "NRev T60 must be positive");
        return nullptr;
    }
    if (mix < 0.0 || mix > 1.0) {
        PyErr_SetString(PyExc_ValueError, "mix must be in [0, 1]");
        return nullptr;
    }
    stk::Stk::setSampleRate(static_cast<stk::StkFloat>(self->sample_rate));
    try {
        const int id = add_node(self, KIND_NREV);
        Node& n = (*self->nodes)[id];
        n.delay_time = t60;
        n.mix = mix;
        auto* rev = new stk::NRev(t60);
        rev->setEffectMix(mix);
        rev->clear();
        n.effect = rev;
        return PyLong_FromLong(id);
    } catch (const stk::StkError& err) {
        PyErr_SetString(PyExc_RuntimeError, err.what());
        return nullptr;
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_jcrev(Engine* self, PyObject* args) {
    double t60 = 1.0;
    double mix = 0.5;
    if (!PyArg_ParseTuple(args, "|dd", &t60, &mix)) {
        return nullptr;
    }
    if (t60 <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "JCRev T60 must be positive");
        return nullptr;
    }
    if (mix < 0.0 || mix > 1.0) {
        PyErr_SetString(PyExc_ValueError, "mix must be in [0, 1]");
        return nullptr;
    }
    stk::Stk::setSampleRate(static_cast<stk::StkFloat>(self->sample_rate));
    try {
        const int id = add_node(self, KIND_JCREV);
        Node& n = (*self->nodes)[id];
        n.delay_time = t60;
        n.mix = mix;
        auto* rev = new stk::JCRev(t60);
        rev->setEffectMix(mix);
        rev->clear();
        n.effect = rev;
        return PyLong_FromLong(id);
    } catch (const stk::StkError& err) {
        PyErr_SetString(PyExc_RuntimeError, err.what());
        return nullptr;
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_prcrev(Engine* self, PyObject* args) {
    double t60 = 1.0;
    double mix = 0.5;
    if (!PyArg_ParseTuple(args, "|dd", &t60, &mix)) {
        return nullptr;
    }
    if (t60 <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "PRCRev T60 must be positive");
        return nullptr;
    }
    if (mix < 0.0 || mix > 1.0) {
        PyErr_SetString(PyExc_ValueError, "mix must be in [0, 1]");
        return nullptr;
    }
    stk::Stk::setSampleRate(static_cast<stk::StkFloat>(self->sample_rate));
    try {
        const int id = add_node(self, KIND_PRCREV);
        Node& n = (*self->nodes)[id];
        n.delay_time = t60;
        n.mix = mix;
        auto* rev = new stk::PRCRev(t60);
        rev->setEffectMix(mix);
        rev->clear();
        n.effect = rev;
        return PyLong_FromLong(id);
    } catch (const stk::StkError& err) {
        PyErr_SetString(PyExc_RuntimeError, err.what());
        return nullptr;
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_chorus(Engine* self, PyObject* args) {
    double base_delay = 6000.0;
    double depth = 0.2;
    double frequency = 1.5;
    double mix = 0.5;
    if (!PyArg_ParseTuple(args, "|dddd", &base_delay, &depth, &frequency, &mix)) {
        return nullptr;
    }
    if (base_delay <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "chorus base_delay must be positive");
        return nullptr;
    }
    if (depth < 0.0 || depth > 1.0) {
        PyErr_SetString(PyExc_ValueError, "chorus depth must be in [0, 1]");
        return nullptr;
    }
    if (frequency <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "chorus frequency must be positive");
        return nullptr;
    }
    if (mix < 0.0 || mix > 1.0) {
        PyErr_SetString(PyExc_ValueError, "mix must be in [0, 1]");
        return nullptr;
    }
    stk::Stk::setSampleRate(static_cast<stk::StkFloat>(self->sample_rate));
    try {
        const int id = add_node(self, KIND_CHORUS);
        Node& n = (*self->nodes)[id];
        n.width = depth;
        n.freq = frequency;
        n.mix = mix;
        auto* chorus = new stk::Chorus(base_delay);
        chorus->setModDepth(depth);
        chorus->setModFrequency(frequency);
        chorus->setEffectMix(mix);
        chorus->clear();
        n.effect = chorus;
        return PyLong_FromLong(id);
    } catch (const stk::StkError& err) {
        PyErr_SetString(PyExc_RuntimeError, err.what());
        return nullptr;
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_pan(Engine* self, PyObject* args) {
    double pan = 0.0;
    if (!PyArg_ParseTuple(args, "|d", &pan)) {
        return nullptr;
    }
    if (pan < -1.0 || pan > 1.0) {
        PyErr_SetString(PyExc_ValueError, "pan must be in [-1, 1]");
        return nullptr;
    }
    try {
        const int id = add_node(self, KIND_PAN);
        (*self->nodes)[id].pan = pan;
        return PyLong_FromLong(id);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_delay(Engine* self, PyObject* args) {
    double max_delay = 1.0;
    double delay = 0.25;
    double mix = 0.3;
    double feedback = 0.0;
    if (!PyArg_ParseTuple(args, "|dddd", &max_delay, &delay, &mix, &feedback)) {
        return nullptr;
    }
    if (max_delay <= 0) {
        PyErr_SetString(PyExc_ValueError, "max delay must be positive");
        return nullptr;
    }
    if (delay < 0 || delay > max_delay) {
        PyErr_SetString(PyExc_ValueError, "delay must be in [0, max_delay]");
        return nullptr;
    }
    if (mix < 0 || mix > 1 || feedback < 0 || feedback > 0.99) {
        PyErr_SetString(PyExc_ValueError, "mix must be in [0, 1] and feedback in [0, 0.99]");
        return nullptr;
    }
    const int max_samps = static_cast<int>(max_delay * self->sample_rate) + 2;
    if (max_samps < 2 || max_samps > (1 << 24)) {
        PyErr_SetString(PyExc_ValueError, "delay buffer size out of range");
        return nullptr;
    }
    try {
        const int id = add_node(self, KIND_DELAY);
        Node& n = (*self->nodes)[id];
        n.delay_time = delay;
        n.mix = mix;
        n.feedback = feedback;
        n.delay_max = max_samps;
        n.delay_pos = 0;
        n.delay_l = new std::vector<float>(static_cast<size_t>(max_samps), 0.0f);
        n.delay_r = new std::vector<float>(static_cast<size_t>(max_samps), 0.0f);
        return PyLong_FromLong(id);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
}

static PyObject* engine_connect(Engine* self, PyObject* args) {
    int src = 0;
    int dst = 0;
    if (!PyArg_ParseTuple(args, "ii", &src, &dst)) {
        return nullptr;
    }
    if (!valid_id(self, src) || !valid_id(self, dst)) {
        PyErr_SetString(PyExc_ValueError, "cannot connect unknown ugen");
        return nullptr;
    }
    Node& node = (*self->nodes)[dst];
    if (is_source(node.kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot connect into a source ugen");
        return nullptr;
    }
    for (int existing : node.inputs) {
        if (existing == src) {
            Py_RETURN_NONE;
        }
    }
    try {
        node.inputs.push_back(src);
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
    Py_RETURN_NONE;
}

static PyObject* engine_set_freq(Engine* self, PyObject* args) {
    int id = 0;
    double freq = 0.0;
    if (!PyArg_ParseTuple(args, "id", &id, &freq)) {
        return nullptr;
    }
    if (!valid_id(self, id)) {
        PyErr_SetString(PyExc_TypeError, "cannot set freq on unknown ugen");
        return nullptr;
    }
    const int kind = (*self->nodes)[id].kind;
    if (!is_osc(kind) && kind != KIND_LPF && kind != KIND_HPF && !is_stk_instrument(kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot set freq on this ugen");
        return nullptr;
    }
    if ((kind == KIND_LPF || kind == KIND_HPF || is_stk_instrument(kind)) && freq <= 0) {
        PyErr_SetString(PyExc_ValueError, "frequency must be positive");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    n.freq = freq;
    if (is_stk_instrument(kind) && n.instrument != nullptr) {
        try {
            n.instrument->setFrequency(freq);
        } catch (const stk::StkError& err) {
            PyErr_SetString(PyExc_RuntimeError, err.what());
            return nullptr;
        }
    }
    Py_RETURN_NONE;
}

static PyObject* engine_get_freq(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id)) {
        PyErr_SetString(PyExc_TypeError, "cannot get freq on unknown ugen");
        return nullptr;
    }
    const int kind = (*self->nodes)[id].kind;
    if (!is_osc(kind) && kind != KIND_LPF && kind != KIND_HPF && !is_stk_instrument(kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot get freq on this ugen");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].freq);
}

static PyObject* engine_set_width(Engine* self, PyObject* args) {
    int id = 0;
    double width = 0.5;
    if (!PyArg_ParseTuple(args, "id", &id, &width)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_SQROSC) {
        PyErr_SetString(PyExc_TypeError, "cannot set width on a non-SqrOsc");
        return nullptr;
    }
    if (width <= 0.0 || width >= 1.0) {
        PyErr_SetString(PyExc_ValueError, "pulse width must be in (0, 1)");
        return nullptr;
    }
    (*self->nodes)[id].width = width;
    Py_RETURN_NONE;
}
static PyObject* engine_get_width(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_SQROSC) {
        PyErr_SetString(PyExc_TypeError, "cannot get width on a non-SqrOsc");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].width);
}

static PyObject* engine_set_gain(Engine* self, PyObject* args) {
    int id = 0;
    double gain = 0.0;
    if (!PyArg_ParseTuple(args, "id", &id, &gain)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_GAIN) {
        PyErr_SetString(PyExc_TypeError, "cannot set gain on a non-Gain");
        return nullptr;
    }
    (*self->nodes)[id].gain = gain;
    Py_RETURN_NONE;
}
static PyObject* engine_get_gain(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_GAIN) {
        PyErr_SetString(PyExc_TypeError, "cannot get gain on a non-Gain");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].gain);
}

static PyObject* engine_set_adsr(Engine* self, PyObject* args) {
    int id = 0;
    double a = 0, d = 0, s = 0, r = 0;
    if (!PyArg_ParseTuple(args, "idddd", &id, &a, &d, &s, &r)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_ADSR) {
        PyErr_SetString(PyExc_TypeError, "cannot set ADSR on a non-ADSR");
        return nullptr;
    }
    if (a < 0 || d < 0 || r < 0 || s < 0 || s > 1) {
        PyErr_SetString(PyExc_ValueError, "ADSR times must be >= 0 and sustain in [0, 1]");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    n.a = a;
    n.d = d;
    n.s = s;
    n.r = r;
    Py_RETURN_NONE;
}
static PyObject* engine_get_adsr(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_ADSR) {
        PyErr_SetString(PyExc_TypeError, "cannot get ADSR on a non-ADSR");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    return Py_BuildValue("(dddd)", n.a, n.d, n.s, n.r);
}

static PyObject* engine_key_on(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_ADSR) {
        PyErr_SetString(PyExc_TypeError, "cannot keyOn a non-ADSR");
        return nullptr;
    }
    (*self->nodes)[id].env_state = ENV_ATTACK;
    Py_RETURN_NONE;
}
static PyObject* engine_key_off(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_ADSR) {
        PyErr_SetString(PyExc_TypeError, "cannot keyOff a non-ADSR");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    n.release_from = n.env_level;
    n.env_state = ENV_RELEASE;
    Py_RETURN_NONE;
}

static PyObject* engine_note_on(Engine* self, PyObject* args) {
    int id = 0;
    double amp = 0.5;
    if (!PyArg_ParseTuple(args, "i|d", &id, &amp)) {
        return nullptr;
    }
    if (!valid_id(self, id) || !is_stk_instrument((*self->nodes)[id].kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot noteOn a non-STK instrument");
        return nullptr;
    }
    if (amp <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "noteOn amplitude must be positive");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    if (n.instrument == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "STK instrument missing");
        return nullptr;
    }
    try {
        n.gain = amp;
        n.instrument->noteOn(n.freq, amp);
    } catch (const stk::StkError& err) {
        PyErr_SetString(PyExc_RuntimeError, err.what());
        return nullptr;
    }
    Py_RETURN_NONE;
}

static PyObject* engine_note_off(Engine* self, PyObject* args) {
    int id = 0;
    double amp = 0.5;
    if (!PyArg_ParseTuple(args, "i|d", &id, &amp)) {
        return nullptr;
    }
    if (!valid_id(self, id) || !is_stk_instrument((*self->nodes)[id].kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot noteOff a non-STK instrument");
        return nullptr;
    }
    if (amp <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "noteOff amplitude must be positive");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    if (n.instrument == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "STK instrument missing");
        return nullptr;
    }
    try {
        n.instrument->noteOff(amp);
    } catch (const stk::StkError& err) {
        PyErr_SetString(PyExc_RuntimeError, err.what());
        return nullptr;
    }
    Py_RETURN_NONE;
}

static PyObject* engine_control_change(Engine* self, PyObject* args) {
    int id = 0;
    int number = 0;
    double value = 0.0;
    if (!PyArg_ParseTuple(args, "iid", &id, &number, &value)) {
        return nullptr;
    }
    if (!valid_id(self, id) || !is_stk_instrument((*self->nodes)[id].kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot controlChange a non-STK instrument");
        return nullptr;
    }
    // STK instruments normalize value with ONE_OVER_128; match their 0–128 range.
    if (value < 0.0 || value > 128.0) {
        PyErr_SetString(PyExc_ValueError, "controlChange value must be in [0, 128]");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    if (n.instrument == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "STK instrument missing");
        return nullptr;
    }
    try {
        n.instrument->controlChange(number, value);
    } catch (const stk::StkError& err) {
        PyErr_SetString(PyExc_RuntimeError, err.what());
        return nullptr;
    }
    Py_RETURN_NONE;
}
static PyObject* engine_env_level(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_ADSR) {
        PyErr_SetString(PyExc_TypeError, "cannot read env level on a non-ADSR");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].env_level);
}

static PyObject* engine_set_pan(Engine* self, PyObject* args) {
    int id = 0;
    double pan = 0.0;
    if (!PyArg_ParseTuple(args, "id", &id, &pan)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_PAN) {
        PyErr_SetString(PyExc_TypeError, "cannot set pan on a non-Pan");
        return nullptr;
    }
    if (pan < -1.0 || pan > 1.0) {
        PyErr_SetString(PyExc_ValueError, "pan must be in [-1, 1]");
        return nullptr;
    }
    (*self->nodes)[id].pan = pan;
    Py_RETURN_NONE;
}
static PyObject* engine_get_pan(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_PAN) {
        PyErr_SetString(PyExc_TypeError, "cannot get pan on a non-Pan");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].pan);
}

static PyObject* engine_set_delay(Engine* self, PyObject* args) {
    int id = 0;
    double delay = 0.0;
    if (!PyArg_ParseTuple(args, "id", &id, &delay)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_DELAY) {
        PyErr_SetString(PyExc_TypeError, "cannot set delay on a non-Delay");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    const double max_sec = static_cast<double>(n.delay_max - 1) / self->sample_rate;
    if (delay < 0 || delay > max_sec + 1e-12) {
        PyErr_SetString(PyExc_ValueError, "delay exceeds max buffer length");
        return nullptr;
    }
    n.delay_time = delay;
    Py_RETURN_NONE;
}
static PyObject* engine_get_delay(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_DELAY) {
        PyErr_SetString(PyExc_TypeError, "cannot get delay on a non-Delay");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].delay_time);
}
static PyObject* engine_set_mix(Engine* self, PyObject* args) {
    int id = 0;
    double mix = 0.0;
    if (!PyArg_ParseTuple(args, "id", &id, &mix)) {
        return nullptr;
    }
    if (!valid_id(self, id)) {
        PyErr_SetString(PyExc_TypeError, "cannot set mix on unknown ugen");
        return nullptr;
    }
    const int kind = (*self->nodes)[id].kind;
    if (kind != KIND_DELAY && !is_stk_effect(kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot set mix on this ugen");
        return nullptr;
    }
    if (mix < 0 || mix > 1) {
        PyErr_SetString(PyExc_ValueError, "mix must be in [0, 1]");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    n.mix = mix;
    if (is_stk_effect(kind) && n.effect != nullptr) {
        n.effect->setEffectMix(mix);
    }
    Py_RETURN_NONE;
}
static PyObject* engine_get_mix(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id)) {
        PyErr_SetString(PyExc_TypeError, "cannot get mix on unknown ugen");
        return nullptr;
    }
    const int kind = (*self->nodes)[id].kind;
    if (kind != KIND_DELAY && !is_stk_effect(kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot get mix on this ugen");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].mix);
}

static PyObject* engine_set_t60(Engine* self, PyObject* args) {
    int id = 0;
    double t60 = 1.0;
    if (!PyArg_ParseTuple(args, "id", &id, &t60)) {
        return nullptr;
    }
    if (!valid_id(self, id) || !is_stk_reverb((*self->nodes)[id].kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot set T60 on a non-reverb");
        return nullptr;
    }
    if (t60 <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "reverb T60 must be positive");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    n.delay_time = t60;
    if (n.effect != nullptr) {
        try {
            if (n.kind == KIND_NREV) {
                static_cast<stk::NRev*>(n.effect)->setT60(t60);
            } else if (n.kind == KIND_JCREV) {
                static_cast<stk::JCRev*>(n.effect)->setT60(t60);
            } else {
                static_cast<stk::PRCRev*>(n.effect)->setT60(t60);
            }
        } catch (const stk::StkError& err) {
            PyErr_SetString(PyExc_RuntimeError, err.what());
            return nullptr;
        }
    }
    Py_RETURN_NONE;
}
static PyObject* engine_get_t60(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || !is_stk_reverb((*self->nodes)[id].kind)) {
        PyErr_SetString(PyExc_TypeError, "cannot get T60 on a non-reverb");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].delay_time);
}

static PyObject* engine_set_mod_depth(Engine* self, PyObject* args) {
    int id = 0;
    double depth = 0.0;
    if (!PyArg_ParseTuple(args, "id", &id, &depth)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_CHORUS) {
        PyErr_SetString(PyExc_TypeError, "cannot set mod depth on a non-Chorus");
        return nullptr;
    }
    if (depth < 0.0 || depth > 1.0) {
        PyErr_SetString(PyExc_ValueError, "chorus depth must be in [0, 1]");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    n.width = depth;
    if (n.effect != nullptr) {
        static_cast<stk::Chorus*>(n.effect)->setModDepth(depth);
    }
    Py_RETURN_NONE;
}
static PyObject* engine_get_mod_depth(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_CHORUS) {
        PyErr_SetString(PyExc_TypeError, "cannot get mod depth on a non-Chorus");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].width);
}

static PyObject* engine_set_mod_frequency(Engine* self, PyObject* args) {
    int id = 0;
    double frequency = 0.0;
    if (!PyArg_ParseTuple(args, "id", &id, &frequency)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_CHORUS) {
        PyErr_SetString(PyExc_TypeError, "cannot set mod frequency on a non-Chorus");
        return nullptr;
    }
    if (frequency <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "chorus frequency must be positive");
        return nullptr;
    }
    Node& n = (*self->nodes)[id];
    n.freq = frequency;
    if (n.effect != nullptr) {
        static_cast<stk::Chorus*>(n.effect)->setModFrequency(frequency);
    }
    Py_RETURN_NONE;
}
static PyObject* engine_get_mod_frequency(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_CHORUS) {
        PyErr_SetString(PyExc_TypeError, "cannot get mod frequency on a non-Chorus");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].freq);
}
static PyObject* engine_set_feedback(Engine* self, PyObject* args) {
    int id = 0;
    double feedback = 0.0;
    if (!PyArg_ParseTuple(args, "id", &id, &feedback)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_DELAY) {
        PyErr_SetString(PyExc_TypeError, "cannot set feedback on a non-Delay");
        return nullptr;
    }
    if (feedback < 0 || feedback > 0.99) {
        PyErr_SetString(PyExc_ValueError, "feedback must be in [0, 0.99]");
        return nullptr;
    }
    (*self->nodes)[id].feedback = feedback;
    Py_RETURN_NONE;
}
static PyObject* engine_get_feedback(Engine* self, PyObject* args) {
    int id = 0;
    if (!PyArg_ParseTuple(args, "i", &id)) {
        return nullptr;
    }
    if (!valid_id(self, id) || (*self->nodes)[id].kind != KIND_DELAY) {
        PyErr_SetString(PyExc_TypeError, "cannot get feedback on a non-Delay");
        return nullptr;
    }
    return PyFloat_FromDouble((*self->nodes)[id].feedback);
}

static void fill_buffer(Engine* self, float* samples, long long n) {
    for (long long i = 0; i < n; ++i) {
        ++self->stamp;
        Frame dac = pull(self, self->dac_id);
        pull(self, self->blackhole_id);
        if (self->channels == 1) {
            samples[i] = 0.5f * (dac.l + dac.r);
        } else {
            samples[2 * i] = dac.l;
            samples[2 * i + 1] = dac.r;
        }
        ++self->now;
    }
}

static PyObject* engine_render(Engine* self, PyObject* args) {
    long long n = 0;
    if (!PyArg_ParseTuple(args, "L", &n)) {
        return nullptr;
    }
    if (n < 0) {
        PyErr_SetString(PyExc_ValueError, "cannot render a negative number of samples");
        return nullptr;
    }
    if (n == 0) {
        return PyBytes_FromStringAndSize(nullptr, 0);
    }
    if (n > (1LL << 27)) {
        PyErr_SetString(PyExc_ValueError, "render size too large");
        return nullptr;
    }
    const Py_ssize_t nbytes = static_cast<Py_ssize_t>(n * self->channels * sizeof(float));
    PyObject* out = PyBytes_FromStringAndSize(nullptr, nbytes);
    if (out == nullptr) {
        return nullptr;
    }
    fill_buffer(self, reinterpret_cast<float*>(PyBytes_AS_STRING(out)), n);
    return out;
}

static int ensure_pa(Engine* self) {
    if (self->pa_ready) {
        return 0;
    }
    const PaError err = Pa_Initialize();
    if (err != paNoError) {
        PyErr_Format(PyExc_RuntimeError, "PortAudio init failed: %s", Pa_GetErrorText(err));
        return -1;
    }
    self->pa_ready = 1;
    return 0;
}

static PyObject* engine_has_output_device(Engine* self, PyObject*) {
    if (ensure_pa(self) < 0) {
        PyErr_Clear();
        Py_RETURN_FALSE;
    }
    if (Pa_GetDefaultOutputDevice() == paNoDevice) {
        Py_RETURN_FALSE;
    }
    Py_RETURN_TRUE;
}

static int ensure_stream(Engine* self) {
    if (self->stream != nullptr) {
        return 0;
    }
    if (ensure_pa(self) < 0) {
        return -1;
    }
    if (Pa_GetDefaultOutputDevice() == paNoDevice) {
        PyErr_SetString(
            PyExc_RuntimeError,
            "no PortAudio output device (live audio unavailable on this host)");
        return -1;
    }
    PaError err = Pa_OpenDefaultStream(
        &self->stream,
        0,
        self->channels,
        paFloat32,
        self->sample_rate,
        256,
        nullptr,
        nullptr);
    if (err != paNoError) {
        self->stream = nullptr;
        PyErr_Format(PyExc_RuntimeError, "PortAudio open failed: %s", Pa_GetErrorText(err));
        return -1;
    }
    err = Pa_StartStream(self->stream);
    if (err != paNoError) {
        Pa_CloseStream(self->stream);
        self->stream = nullptr;
        PyErr_Format(PyExc_RuntimeError, "PortAudio start failed: %s", Pa_GetErrorText(err));
        return -1;
    }
    return 0;
}

static PyObject* engine_start(Engine* self, PyObject*) {
    if (ensure_stream(self) < 0) {
        return nullptr;
    }
    Py_RETURN_NONE;
}

static PyObject* engine_stop(Engine* self, PyObject*) {
    engine_close_stream(self);
    Py_RETURN_NONE;
}

static PyObject* engine_play(Engine* self, PyObject* args) {
    long long n = 0;
    if (!PyArg_ParseTuple(args, "L", &n)) {
        return nullptr;
    }
    if (n < 0) {
        PyErr_SetString(PyExc_ValueError, "cannot play a negative number of samples");
        return nullptr;
    }
    if (n == 0) {
        Py_RETURN_NONE;
    }
    if (ensure_stream(self) < 0) {
        return nullptr;
    }
    if (n > (1LL << 22)) {
        PyErr_SetString(PyExc_ValueError, "play block too large");
        return nullptr;
    }
    std::vector<float> buf;
    try {
        buf.resize(static_cast<size_t>(n * self->channels));
    } catch (const std::bad_alloc&) {
        PyErr_NoMemory();
        return nullptr;
    }
    fill_buffer(self, buf.data(), n);
    // Blocking device wait — wall clock for the sound card, not musical time.
    PaError err = paNoError;
    Py_BEGIN_ALLOW_THREADS
    err = Pa_WriteStream(self->stream, buf.data(), static_cast<unsigned long>(n));
    Py_END_ALLOW_THREADS
    if (err != paNoError && err != paOutputUnderflowed) {
        PyErr_Format(PyExc_RuntimeError, "PortAudio write failed: %s", Pa_GetErrorText(err));
        return nullptr;
    }
    Py_RETURN_NONE;
}

static PyObject* engine_play_buffer(Engine* self, PyObject* args) {
    Py_buffer view;
    if (!PyArg_ParseTuple(args, "y*", &view)) {
        return nullptr;
    }
    if (view.len == 0) {
        PyBuffer_Release(&view);
        Py_RETURN_NONE;
    }
    if (view.itemsize != 1) {
        PyBuffer_Release(&view);
        PyErr_SetString(PyExc_TypeError, "play_buffer expects a contiguous bytes-like float32 buffer");
        return nullptr;
    }
    const Py_ssize_t frame_bytes =
        static_cast<Py_ssize_t>(self->channels) * static_cast<Py_ssize_t>(sizeof(float));
    if (frame_bytes <= 0 || view.len % frame_bytes != 0) {
        PyBuffer_Release(&view);
        PyErr_SetString(
            PyExc_ValueError,
            "play_buffer length must be an integer number of interleaved float32 frames");
        return nullptr;
    }
    const long long n = static_cast<long long>(view.len / frame_bytes);
    if (n > (1LL << 22)) {
        PyBuffer_Release(&view);
        PyErr_SetString(PyExc_ValueError, "play_buffer block too large");
        return nullptr;
    }
    if (ensure_stream(self) < 0) {
        PyBuffer_Release(&view);
        return nullptr;
    }
    // Copy so we can release the Python buffer before the blocking device wait.
    std::vector<float> buf;
    try {
        buf.resize(static_cast<size_t>(n * self->channels));
    } catch (const std::bad_alloc&) {
        PyBuffer_Release(&view);
        PyErr_NoMemory();
        return nullptr;
    }
    std::memcpy(buf.data(), view.buf, static_cast<size_t>(view.len));
    PyBuffer_Release(&view);
    PaError err = paNoError;
    Py_BEGIN_ALLOW_THREADS
    err = Pa_WriteStream(self->stream, buf.data(), static_cast<unsigned long>(n));
    Py_END_ALLOW_THREADS
    if (err != paNoError && err != paOutputUnderflowed) {
        PyErr_Format(PyExc_RuntimeError, "PortAudio write failed: %s", Pa_GetErrorText(err));
        return nullptr;
    }
    Py_RETURN_NONE;
}

static PyMethodDef engine_methods[] = {
    {"sample_rate", reinterpret_cast<PyCFunction>(engine_sample_rate), METH_NOARGS, nullptr},
    {"channels", reinterpret_cast<PyCFunction>(engine_channels), METH_NOARGS, nullptr},
    {"now_samples", reinterpret_cast<PyCFunction>(engine_now), METH_NOARGS, nullptr},
    {"dac_id", reinterpret_cast<PyCFunction>(engine_dac_id), METH_NOARGS, nullptr},
    {"blackhole_id", reinterpret_cast<PyCFunction>(engine_blackhole_id), METH_NOARGS, nullptr},
    {"sinosc", reinterpret_cast<PyCFunction>(engine_sinosc), METH_VARARGS, nullptr},
    {"triosc", reinterpret_cast<PyCFunction>(engine_triosc), METH_VARARGS, nullptr},
    {"sawosc", reinterpret_cast<PyCFunction>(engine_sawosc), METH_VARARGS, nullptr},
    {"sqrosc", reinterpret_cast<PyCFunction>(engine_sqrosc), METH_VARARGS, nullptr},
    {"noise", reinterpret_cast<PyCFunction>(engine_noise), METH_NOARGS, nullptr},
    {"gain", reinterpret_cast<PyCFunction>(engine_gain), METH_VARARGS, nullptr},
    {"adsr", reinterpret_cast<PyCFunction>(engine_adsr), METH_VARARGS, nullptr},
    {"lpf", reinterpret_cast<PyCFunction>(engine_lpf), METH_VARARGS, nullptr},
    {"hpf", reinterpret_cast<PyCFunction>(engine_hpf), METH_VARARGS, nullptr},
    {"pan", reinterpret_cast<PyCFunction>(engine_pan), METH_VARARGS, nullptr},
    {"delay", reinterpret_cast<PyCFunction>(engine_delay), METH_VARARGS, nullptr},
    {"clarinet", reinterpret_cast<PyCFunction>(engine_clarinet), METH_VARARGS, nullptr},
    {"blowbotl", reinterpret_cast<PyCFunction>(engine_blowbotl), METH_VARARGS, nullptr},
    {"plucked", reinterpret_cast<PyCFunction>(engine_plucked), METH_VARARGS, nullptr},
    {"brass", reinterpret_cast<PyCFunction>(engine_brass), METH_VARARGS, nullptr},
    {"saxofony", reinterpret_cast<PyCFunction>(engine_saxofony), METH_VARARGS, nullptr},
    {"rhodey", reinterpret_cast<PyCFunction>(engine_rhodey), METH_VARARGS, nullptr},
    {"beethree", reinterpret_cast<PyCFunction>(engine_beethree), METH_VARARGS, nullptr},
    {"modalbar", reinterpret_cast<PyCFunction>(engine_modalbar), METH_VARARGS, nullptr},
    {"nrev", reinterpret_cast<PyCFunction>(engine_nrev), METH_VARARGS, nullptr},
    {"jcrev", reinterpret_cast<PyCFunction>(engine_jcrev), METH_VARARGS, nullptr},
    {"prcrev", reinterpret_cast<PyCFunction>(engine_prcrev), METH_VARARGS, nullptr},
    {"chorus", reinterpret_cast<PyCFunction>(engine_chorus), METH_VARARGS, nullptr},
    {"connect", reinterpret_cast<PyCFunction>(engine_connect), METH_VARARGS, nullptr},
    {"set_freq", reinterpret_cast<PyCFunction>(engine_set_freq), METH_VARARGS, nullptr},
    {"get_freq", reinterpret_cast<PyCFunction>(engine_get_freq), METH_VARARGS, nullptr},
    {"set_width", reinterpret_cast<PyCFunction>(engine_set_width), METH_VARARGS, nullptr},
    {"get_width", reinterpret_cast<PyCFunction>(engine_get_width), METH_VARARGS, nullptr},
    {"set_gain", reinterpret_cast<PyCFunction>(engine_set_gain), METH_VARARGS, nullptr},
    {"get_gain", reinterpret_cast<PyCFunction>(engine_get_gain), METH_VARARGS, nullptr},
    {"set_adsr", reinterpret_cast<PyCFunction>(engine_set_adsr), METH_VARARGS, nullptr},
    {"get_adsr", reinterpret_cast<PyCFunction>(engine_get_adsr), METH_VARARGS, nullptr},
    {"key_on", reinterpret_cast<PyCFunction>(engine_key_on), METH_VARARGS, nullptr},
    {"key_off", reinterpret_cast<PyCFunction>(engine_key_off), METH_VARARGS, nullptr},
    {"note_on", reinterpret_cast<PyCFunction>(engine_note_on), METH_VARARGS, nullptr},
    {"note_off", reinterpret_cast<PyCFunction>(engine_note_off), METH_VARARGS, nullptr},
    {"control_change", reinterpret_cast<PyCFunction>(engine_control_change), METH_VARARGS, nullptr},
    {"env_level", reinterpret_cast<PyCFunction>(engine_env_level), METH_VARARGS, nullptr},
    {"set_pan", reinterpret_cast<PyCFunction>(engine_set_pan), METH_VARARGS, nullptr},
    {"get_pan", reinterpret_cast<PyCFunction>(engine_get_pan), METH_VARARGS, nullptr},
    {"set_delay", reinterpret_cast<PyCFunction>(engine_set_delay), METH_VARARGS, nullptr},
    {"get_delay", reinterpret_cast<PyCFunction>(engine_get_delay), METH_VARARGS, nullptr},
    {"set_mix", reinterpret_cast<PyCFunction>(engine_set_mix), METH_VARARGS, nullptr},
    {"get_mix", reinterpret_cast<PyCFunction>(engine_get_mix), METH_VARARGS, nullptr},
    {"set_t60", reinterpret_cast<PyCFunction>(engine_set_t60), METH_VARARGS, nullptr},
    {"get_t60", reinterpret_cast<PyCFunction>(engine_get_t60), METH_VARARGS, nullptr},
    {"set_mod_depth", reinterpret_cast<PyCFunction>(engine_set_mod_depth), METH_VARARGS, nullptr},
    {"get_mod_depth", reinterpret_cast<PyCFunction>(engine_get_mod_depth), METH_VARARGS, nullptr},
    {"set_mod_frequency", reinterpret_cast<PyCFunction>(engine_set_mod_frequency), METH_VARARGS, nullptr},
    {"get_mod_frequency", reinterpret_cast<PyCFunction>(engine_get_mod_frequency), METH_VARARGS, nullptr},
    {"set_feedback", reinterpret_cast<PyCFunction>(engine_set_feedback), METH_VARARGS, nullptr},
    {"get_feedback", reinterpret_cast<PyCFunction>(engine_get_feedback), METH_VARARGS, nullptr},
    {"render", reinterpret_cast<PyCFunction>(engine_render), METH_VARARGS, nullptr},
    {"has_output_device", reinterpret_cast<PyCFunction>(engine_has_output_device), METH_NOARGS, nullptr},
    {"start", reinterpret_cast<PyCFunction>(engine_start), METH_NOARGS, nullptr},
    {"stop", reinterpret_cast<PyCFunction>(engine_stop), METH_NOARGS, nullptr},
    {"play", reinterpret_cast<PyCFunction>(engine_play), METH_VARARGS, nullptr},
    {"play_buffer", reinterpret_cast<PyCFunction>(engine_play_buffer), METH_VARARGS, nullptr},
    {nullptr, nullptr, 0, nullptr},
};

static PyTypeObject EngineType = {
    PyVarObject_HEAD_INIT(nullptr, 0)
};

static PyModuleDef moduledef = {
    PyModuleDef_HEAD_INIT,
    "_audio",
    "Sample-accurate mono/stereo UGen graph with optional PortAudio output.",
    -1,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

PyMODINIT_FUNC PyInit__audio(void) {
    EngineType.tp_name = "torq._audio.Engine";
    EngineType.tp_basicsize = sizeof(Engine);
    EngineType.tp_dealloc = reinterpret_cast<destructor>(engine_dealloc);
    EngineType.tp_flags = Py_TPFLAGS_DEFAULT;
    EngineType.tp_new = engine_new;
    EngineType.tp_methods = engine_methods;
    if (PyType_Ready(&EngineType) < 0) {
        return nullptr;
    }
    PyObject* module = PyModule_Create(&moduledef);
    if (module == nullptr) {
        return nullptr;
    }
    Py_INCREF(&EngineType);
    if (PyModule_AddObject(module, "Engine", reinterpret_cast<PyObject*>(&EngineType)) < 0) {
        Py_DECREF(&EngineType);
        Py_DECREF(module);
        return nullptr;
    }
    return module;
}
