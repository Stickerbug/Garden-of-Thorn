async prior => {
    const bridge = window.GtnStoryLocal;
    function require(ok, message) { if (!ok) throw new Error('story restore: ' + message); }
    function canonical(value) {
        if (value === null || typeof value !== 'object') return JSON.stringify(value);
        if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
        return '{' + Object.keys(value).sort().map(key => JSON.stringify(key) + ':' + canonical(value[key])).join(',') + '}';
    }
    require(bridge && !bridge.isActive() && bridge.snapshot().seq === 0, 'document was not fresh');
    const t = performance.now();
    const started = await bridge.start('common_flower');  // Original bridge start also fetches latest verified resume.
    const startResumeMs = performance.now() - t;
    const view = bridge.snapshot();
    require(started.success && !started.created && started.run.id === prior.runId && started.run.seed === prior.seed
        && started.run.content_version === prior.contentVersion, 'did not reopen persistent run');
    require(started.state.phase === 'journey_setup', 'start must still return its original baseline state');
    require(view.active && view.seq === prior.seq && view.floor === prior.state.current_floor && view.phase === prior.state.phase
        && view.lastError === '' && view.pendingActions === 0 && view.digest === prior.digest, 'bridge did not re-align with the row upon reload');
    return {...view, startResumeMs};
}
