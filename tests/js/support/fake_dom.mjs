// A minimal stand-in for the browser DOM: just what the frontend modules under test touch.
// Node has no `document`; the modules that build elements (board, keyboard, hints) and those
// that look one up at import time (announce, toast) run against this instead.

/** Inline style stand-in: plain properties, plus custom properties set by name. */
class FakeStyle {
  constructor() {
    this.custom = new Map();
  }

  setProperty(name, value) {
    this.custom.set(name, String(value));
  }

  getPropertyValue(name) {
    return this.custom.get(name) ?? '';
  }
}

/** Element stand-in: children, classes, attributes, listeners and the plain properties used. */
export class FakeElement {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.textContent = '';
    this.hidden = false;
    this.title = '';
    this.disabled = false;
    this.value = '';
    this.style = new FakeStyle();
    this.attributes = new Map();
    this.listeners = new Map();
    this.classes = new Set();
    this.classList = {
      add: (...names) => names.forEach((name) => this.classes.add(name)),
      remove: (...names) => names.forEach((name) => this.classes.delete(name)),
      contains: (name) => this.classes.has(name),
      toggle: (name, force) => {
        const on = force ?? !this.classes.has(name);
        if (on) this.classes.add(name);
        else this.classes.delete(name);
        return on;
      },
    };
  }

  get className() {
    return [...this.classes].join(' ');
  }

  set className(value) {
    this.classes = new Set(value.split(' ').filter(Boolean));
  }

  // The modules only ever clear an element this way; any other markup would need a parser.
  set innerHTML(value) {
    if (value !== '') throw new Error('FakeElement only supports clearing innerHTML');
    this.children = [];
  }

  // Reading it forces a reflow in a browser (board.js restarts an animation that way).
  get offsetWidth() {
    return 0;
  }

  append(...nodes) {
    this.children.push(...nodes);
  }

  appendChild(node) {
    this.children.push(node);
    return node;
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  getAttribute(name) {
    return this.attributes.get(name) ?? null;
  }

  addEventListener(type, listener) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }

  removeEventListener(type, listener) {
    this.listeners.set(type, (this.listeners.get(type) ?? []).filter((l) => l !== listener));
  }

  dispatch(type, event = {}) {
    for (const listener of this.listeners.get(type) ?? []) listener(event);
  }

  click() {
    this.dispatch('click');
  }
}

/** Document stand-in: creates elements, keeps one element per id, takes document listeners. */
class FakeDocument extends FakeElement {
  constructor() {
    super('#document');
    this.documentElement = new FakeElement('html');
    this.body = new FakeElement('body');
    this.byId = new Map();
  }

  createElement(tagName) {
    return new FakeElement(tagName);
  }

  getElementById(id) {
    if (!this.byId.has(id)) this.byId.set(id, new FakeElement('div'));
    return this.byId.get(id);
  }
}

/**
 * Install the fake DOM as Node's globals (`document`, `window`, `getComputedStyle`,
 * `requestAnimationFrame`); import the modules under test after this (dynamic
 * `import()`), since some of them read the DOM as soon as they load.
 *
 * @returns {FakeDocument} The installed document.
 */
export function installFakeDom() {
  const document = new FakeDocument();
  globalThis.document = document;
  globalThis.window = globalThis;
  // No stylesheet here: a CSS custom property reads as the root's inline value, unset
  // unless a test sets it (`document.documentElement.style.setProperty(...)`).
  globalThis.getComputedStyle = (element) => element.style;
  globalThis.requestAnimationFrame = (callback) => setTimeout(callback, 0);
  return document;
}

/**
 * Every element under `root` (itself excluded), depth first.
 *
 * @param {FakeElement} root Where to start.
 * @returns {FakeElement[]} Its descendants.
 */
export function descendants(root) {
  return root.children.flatMap((child) => [child, ...descendants(child)]);
}

/**
 * The text of every element under `root` that has the given class, in document order.
 *
 * @param {FakeElement} root Where to look.
 * @param {string} className Class to match.
 * @returns {string[]} Their texts.
 */
export function textsOfClass(root, className) {
  return descendants(root).filter((el) => el.classList.contains(className)).map((el) => el.textContent);
}
