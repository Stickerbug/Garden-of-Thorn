/* 本地模式爬塔：在 Web Worker 里跑同一份 Pyodide 引擎，服务端只校验检查点。
 *
 * 设计见 docs/aegis/plans/2026-11-13-story-local-engine.md：
 * - 层层切换与每场战斗结束各上传一次检查点；
 * - 每个检查点带自上次成功上传以来的动作日志与最终状态摘要；
 * - 服务端重放不一致时回滚到最近一次已校验存档。
 */
(function () {
    'use strict';

    const versionQuery = document.currentScript
        ? new URL(document.currentScript.src, location.href).search
        : '';
    const WORKER_URL = '/static/story-engine/engine-worker.js' + versionQuery;
    const REQUEST_TIMEOUT_MS = 20000;

    const state = {
        active: false,
        run: null,
        seq: 0,
        lastDigest: '',
        stateDigest: '',
        log: [],
        worker: null,
        nextId: 1,
        pending: new Map(),
        listeners: new Set(),
        lastError: '',
        engineDigest: '',
    };

    function snapshot() {
        return {
            active: state.active,
            runId: state.run ? state.run.id : '',
            seq: state.seq,
            floor: state.run && state.run.state ? state.run.state.current_floor : 0,
            phase: state.run && state.run.state ? state.run.state.phase : '',
            digest: state.stateDigest,
            pendingActions: state.log.length,
            lastError: state.lastError,
        };
    }

    function notify() {
        const view = snapshot();
        state.listeners.forEach((fn) => {
            try {
                fn(view);
            } catch (error) {
                console.warn('[story-local] listener failed', error);
            }
        });
    }

    async function requestJson(url, options) {
        const response = await fetch(url, {
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            ...options,
        });
        let payload = null;
        try {
            payload = await response.json();
        } catch (error) {
            payload = null;
        }
        if (!response.ok) {
            const failure = new Error((payload && (payload.error || payload.message)) || `HTTP ${response.status}`);
            failure.status = response.status;
            failure.payload = payload || {};
            throw failure;
        }
        return payload || {};
    }

    function ensureWorker() {
        if (state.worker) return state.worker;
        const worker = new Worker(WORKER_URL);
        worker.onmessage = (event) => {
            const message = event.data || {};
            const entry = state.pending.get(message.id);
            if (!entry) return;
            state.pending.delete(message.id);
            if (message.type === 'error') {
                entry.reject(new Error(message.message || 'engine error'));
            } else {
                entry.resolve(message.type === 'ready' ? message : message.result);
            }
        };
        worker.onerror = (event) => {
            const error = new Error((event && event.message) || 'worker failed');
            state.pending.forEach((entry) => entry.reject(error));
            state.pending.clear();
        };
        state.worker = worker;
        return worker;
    }

    function send(type, payload, timeoutMs = REQUEST_TIMEOUT_MS) {
        const worker = ensureWorker();
        const id = state.nextId++;
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => {
                state.pending.delete(id);
                reject(new Error('engine timeout'));
            }, timeoutMs);
            state.pending.set(id, {
                resolve: (value) => {
                    clearTimeout(timer);
                    resolve(value);
                },
                reject: (error) => {
                    clearTimeout(timer);
                    reject(error);
                },
            });
            worker.postMessage({ type, id, payload });
        });
    }

    let booted;
    function boot(timeoutMs = 30000) {
        if (!booted) {
            booted = send('boot', {}, timeoutMs).then((ready) => {
                state.engineDigest = ready.engineDigest || '';
                if (!state.engineDigest) throw new Error('故事规则包版本不可用');
                return ready;
            }).catch((error) => {
                state.worker?.terminate();
                state.worker = null;
                booted = null;
                throw error;
            });
        }
        return booted;
    }

    function useRun(result) {
        state.run = { ...result.run, state: result.state };
        state.seq = Number(result.checkpoint?.seq || 0);
        state.lastDigest = String(result.checkpoint?.server_digest || '');
        state.stateDigest = state.lastDigest;
        state.log = [];
        state.lastError = '';
        state.active = result.engine_digest === state.engineDigest;
        notify();
        if (!state.active) throw new Error('故事规则包已更新');
        return result;
    }

    async function start(characterId) {
        await boot();
        const result = await requestJson('/api/story/run/local/start', {
            method: 'POST',
            body: JSON.stringify({ character_id: characterId || 'common_flower', engine_digest: state.engineDigest }),
        });
        return restore(result.run.id);
    }

    async function restore(runId) {
        await boot();
        const result = await requestJson('/api/story/run/local/resume', {
            method: 'POST',
            body: JSON.stringify({ run_id: runId }),
        });
        return useRun(result);
    }

    function checkpointKind(previous, next) {
        const previousPhase = String((previous && previous.phase) || '');
        const nextPhase = String((next && next.phase) || '');
        if (previousPhase === 'combat' && nextPhase !== 'combat') return 'combat';
        const previousFloor = Number((previous && previous.current_floor) || 0);
        const nextFloor = Number((next && next.current_floor) || 0);
        if (nextFloor > previousFloor) return 'floor';
        return '';
    }

    async function apply(actionType, payload) {
        if (!state.active || !state.run) throw new Error('local run not started');
        const previousRun = state.run;
        const previousState = previousRun.state;
        const previousDigest = state.stateDigest;
        const pendingCount = state.log.length;
        const result = await send('step', {
            state: previousState,
            action_type: actionType,
            payload: payload || {},
            seed: state.run.seed,
        });
        state.log.push({ type: actionType, payload: payload || {} });
        state.run = {
            ...state.run,
            state: result.state,
            state_version: (state.run.state_version || 1) + 1,
        };
        state.stateDigest = result.digest || '';
        notify();
        const accountChanged = previousState.event_bank !== result.state.event_bank
            || (result.events || []).some((event) => event.type === 'dew_spent');
        const kind = accountChanged ? 'account' : checkpointKind(previousState, result.state);
        if (kind) {
            const predictedRun = state.run;
            try {
                await checkpoint(kind);
            } catch (error) {
                if (state.run === predictedRun) {
                    state.run = previousRun;
                    state.stateDigest = previousDigest;
                    state.log.length = pendingCount;
                    notify();
                }
                throw error;
            }
        }
        return { run: state.run, events: result.events || [], local: true };
    }

    async function checkpoint(kind) {
        if (!state.active || !state.run) throw new Error('local run not started');
        if (!state.log.length) return null;
        const actions = state.log.slice();
        const body = {
            run_id: state.run.id,
            seq: state.seq + 1,
            kind: kind || 'floor',
            floor: Number((state.run.state && state.run.state.current_floor) || 0),
            actions,
            client_digest: state.stateDigest,
            prev_digest: state.lastDigest,
            engine_digest: state.engineDigest,
        };
        try {
            const result = await requestJson('/api/story/run/local/checkpoint', {
                method: 'POST',
                body: JSON.stringify(body),
            });
            state.seq = Number(result.seq || body.seq);
            state.lastDigest = String(result.server_digest || state.stateDigest);
            state.log = state.log.slice(actions.length);
            if (result.checkpoint?.state) state.run = { ...state.run, state: result.checkpoint.state };
            state.lastError = '';
            notify();
            return result;
        } catch (error) {
            if (error.status === 409) {
                state.lastError = error.payload && error.payload.error === 'STORY_CHECKPOINT_MISMATCH'
                    ? 'checkpoint_mismatch'
                    : (error.payload && error.payload.error) || 'checkpoint_rejected';
                notify();
                await resume();
            }
            throw error;
        }
    }

    function resume() {
        if (!state.run) throw new Error('local run not started');
        return restore(state.run.id);
    }

    window.GtnStoryLocal = {
        isActive: () => Boolean(state.active),
        currentRun: () => state.run,
        start,
        restore,
        apply,
        resume,
        checkpoint,
        boot,
        subscribe(fn) {
            state.listeners.add(fn);
            return () => state.listeners.delete(fn);
        },
        snapshot,
    };
})();
