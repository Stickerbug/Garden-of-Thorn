/* Init adapter for the sealed UI fixture; not a runtime alternative detector. */
(options => {
  'use strict';
  const {cqiMissing, flexBroken} = options;
  const css = window.CSS;
  const element = Element.prototype;
  const supports = Object.getOwnPropertyDescriptor(css, 'supports');
  const bounding = Object.getOwnPropertyDescriptor(element, 'getBoundingClientRect');
  if (typeof supports?.value !== 'function' || typeof bounding?.value !== 'function') {
    throw new Error('Cannot instrument native capability inputs');
  }
  const evidence = {queries: [], flex: []};
  const rectArray = r => [r.x, r.y, r.width, r.height];

  function query(...args) {
    const native = Reflect.apply(supports.value, this, args);
    if (args.length !== 2 || !((args[0] === 'width' && args[1] === '1cqi') ||
        (args[0] === 'container-type' && args[1] === 'inline-size'))) return native;
    const observed = args[0] === 'width' && cqiMissing ? false : native;
    evidence.queries.push({args, native, observed});
    return observed;
  }

  function isDetectorLabel(label) {
    const middle = label.parentElement;
    const host = middle?.parentElement;
    // Only the real, hidden, temporary three-column detector, never a visible card.
    return label.tagName === 'SPAN' && middle?.tagName === 'SPAN' && host?.tagName === 'DIV' &&
      host.parentElement === document.body && host.getAttribute('aria-hidden') === 'true' &&
      host.style.position === 'fixed' && host.style.left === '-10000px' &&
      host.style.width === '100px' && host.style.height === '20px' && host.style.visibility === 'hidden' &&
      host.style.display === 'flex' && host.style.justifyContent === 'space-between' &&
      host.childElementCount === 3 && host.children[1] === middle &&
      middle.childElementCount === 1 && middle.style.display === 'flex' &&
      middle.style.justifyContent === 'center' && label.style.width === '10px' && label.style.height === '10px';
  }

  function measure(...args) {
    const native = Reflect.apply(bounding.value, this, args);
    if (!isDetectorLabel(this)) return native;
    const host = Reflect.apply(bounding.value, this.parentElement.parentElement, []);
    // A synthetic detector response: Edge still lays out every element with its actual engine.
    const observed = flexBroken ? new DOMRect(native.x + 8, native.y, native.width, native.height) : native;
    evidence.flex.push({host: rectArray(host), native: rectArray(native), observed: rectArray(observed)});
    return observed;
  }

  Object.defineProperty(css, 'supports', {...supports, value: query});
  Object.defineProperty(element, 'getBoundingClientRect', {...bounding, value: measure});
  window.GTNCapabilityProbeRestore = () => {
    const owned = css.supports === query && element.getBoundingClientRect === measure;
    if (css.supports === query) Object.defineProperty(css, 'supports', supports);
    if (element.getBoundingClientRect === measure) Object.defineProperty(element, 'getBoundingClientRect', bounding);
    delete window.GTNCapabilityProbeRestore;
    return {...evidence, restored: owned && css.supports === supports.value &&
      element.getBoundingClientRect === bounding.value};
  };
})
