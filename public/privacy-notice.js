/* First-visit privacy notice. It stays dormant until CIFRO_PRIVACY is configured. */
(() => {
  'use strict';

  const STORAGE_KEY = 'cifroPrivacyNoticeAckVersion';
  const DEFAULT_PARAGRAPHS = [
    'Не указывайте пароли, коды, номера карт и другие личные данные.',
    'Сайт проверяет текст перед отправкой ИИ, но фильтр может пропустить такие данные.',
    'Для распознавания речи голос передаётся сервису МАИ.'
  ];
  const DEFAULT_ACKNOWLEDGEMENT = 'Нажимая «Принять», вы подтверждаете, что ознакомились с предупреждением. Это не заменяет отдельного разрешения на передачу голоса.';

  let config = null;
  let dialog = null;
  let heading = null;
  let content = null;
  let actions = null;
  let closeButton = null;
  let returnFocus = null;
  const memoryAcknowledgements = new Set();

  function normalizeConfig(value) {
    if (!value || typeof value !== 'object') return null;
    const version = String(value.version || '').trim();
    const storage = String(value.storage || '').trim();
    const policyHref = String(value.policyHref || '').trim();
    if (!version || storage !== 'session' || !policyHref) return null;

    const paragraphs = (Array.isArray(value.paragraphs) ? value.paragraphs : DEFAULT_PARAGRAPHS)
      .filter(item => typeof item === 'string' && item.trim())
      .slice(0, 3)
      .map(item => item.trim());
    if (!paragraphs.length) return null;

    return {
      version,
      policyHref: addPolicyCacheVersion(policyHref),
      title: String(value.title || 'Перед началом').trim(),
      paragraphs,
      acceptLabel: String(value.acceptLabel || 'Принять').trim(),
      acknowledgement: String(value.acknowledgement || DEFAULT_ACKNOWLEDGEMENT).trim(),
      policyLabel: String(value.detailsLabel || 'Подробнее об обработке данных').trim()
    };
  }

  function addPolicyCacheVersion(href) {
    if (/[?&]v=/.test(href)) return href;
    const hashAt = href.indexOf('#');
    const base = hashAt < 0 ? href : href.slice(0, hashAt);
    const hash = hashAt < 0 ? '' : href.slice(hashAt);
    return `${base}${base.includes('?') ? '&' : '?'}v=20261118-1${hash}`;
  }

  function isAcknowledged() {
    if (!config) return false;
    if (memoryAcknowledgements.has(config.version)) return true;
    try {
      return window.sessionStorage?.getItem(STORAGE_KEY) === config.version;
    } catch {
      return false;
    }
  }

  function saveAcknowledgement() {
    if (!config) return;
    memoryAcknowledgements.add(config.version);
    try {
      window.sessionStorage?.setItem(STORAGE_KEY, config.version);
    } catch {}
  }

  function focusableElements() {
    if (!dialog) return [];
    return [...dialog.querySelectorAll('button:not([disabled]), a[href]')]
      .filter(element => !element.hidden);
  }

  function setAppModalState(open) {
    const app = document.querySelector('#app');
    if (!app) return;

    if (open) {
      dialog.appState = {
        element: app,
        inert: Boolean(app.inert),
        ariaHidden: app.getAttribute('aria-hidden')
      };
      app.inert = true;
      app.setAttribute('aria-hidden', 'true');
      return;
    }

    const state = dialog.appState;
    if (state?.element !== app) return;
    app.inert = state.inert;
    if (state.ariaHidden === null) app.removeAttribute('aria-hidden');
    else app.setAttribute('aria-hidden', state.ariaHidden);
    dialog.appState = null;
  }

  function buildDialog() {
    if (dialog) return;
    dialog = document.createElement('div');
    dialog.className = 'privacy-notice-dialog';
    dialog.hidden = true;
    dialog.setAttribute('role', 'dialog');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-labelledby', 'privacy-notice-title');
    dialog.setAttribute('aria-describedby', 'privacy-notice-copy');

    const panel = document.createElement('section');
    panel.className = 'privacy-notice-panel';
    panel.tabIndex = -1;
    const header = document.createElement('header');
    header.className = 'privacy-notice-header';
    heading = document.createElement('h2');
    heading.id = 'privacy-notice-title';
    closeButton = document.createElement('button');
    closeButton.type = 'button';
    closeButton.className = 'privacy-notice-close';
    closeButton.setAttribute('aria-label', 'Закрыть без подтверждения');
    closeButton.textContent = '×';
    header.append(heading, closeButton);

    content = document.createElement('div');
    content.className = 'privacy-notice-content';
    content.id = 'privacy-notice-copy';
    actions = document.createElement('div');
    actions.className = 'privacy-notice-actions';
    panel.append(header, content, actions);
    dialog.append(panel);
    document.body.append(dialog);

    closeButton.addEventListener('click', closeDialog);
    dialog.addEventListener('click', event => {
      if (event.target === dialog) closeDialog();
    });
    dialog.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeDialog();
        return;
      }
      if (event.key !== 'Tab') return;
      const items = focusableElements();
      if (!items.length) {
        event.preventDefault();
        panel.focus();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
  }

  function configurePolicyLink(link, label = config?.policyLabel) {
    if (!link || !config) return;
    link.href = config.policyHref;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = label;
    link.hidden = false;
  }

  function renderNotice() {
    if (!dialog || !config) return;
    heading.textContent = config.title;
    closeButton.setAttribute('aria-label', 'Закрыть без подтверждения');
    content.replaceChildren();
    config.paragraphs.forEach(text => {
      const paragraph = document.createElement('p');
      paragraph.textContent = text;
      content.append(paragraph);
    });

    const policyLink = document.createElement('a');
    policyLink.className = 'privacy-notice-policy-link';
    configurePolicyLink(policyLink);
    content.append(policyLink);

    actions.replaceChildren();
    const acknowledgement = document.createElement('p');
    acknowledgement.className = 'privacy-notice-acknowledgement';
    acknowledgement.textContent = config.acknowledgement;
    const acceptButton = document.createElement('button');
    acceptButton.type = 'button';
    acceptButton.className = 'btn privacy-notice-accept';
    acceptButton.textContent = config.acceptLabel;
    acceptButton.setAttribute('aria-label', config.acceptLabel);
    acceptButton.addEventListener('click', acceptNotice);
    actions.append(acknowledgement, acceptButton);
    acceptButton.focus();
  }

  function openNotice() {
    if (!config) return;
    if (!dialog) buildDialog();
    if (!dialog.hidden) return;
    returnFocus = document.activeElement;
    setAppModalState(true);
    document.body.classList.add('privacy-notice-open');
    dialog.hidden = false;
    renderNotice();
  }

  function closeDialog() {
    if (!dialog || dialog.hidden) return;
    dialog.hidden = true;
    document.body.classList.remove('privacy-notice-open');
    setAppModalState(false);
    const focusTarget = returnFocus;
    returnFocus = null;
    if (focusTarget?.isConnected && typeof focusTarget.focus === 'function') focusTarget.focus();
  }

  function acceptNotice() {
    saveAcknowledgement();
    closeDialog();
  }

  function ensurePolicyLinks() {
    configurePolicyLink(document.querySelector('[data-privacy-policy]'), 'Конфиденциальность ↗');
  }

  function init(value = window.CIFRO_PRIVACY) {
    const next = normalizeConfig(value);
    if (!next) return false;
    config = next;
    buildDialog();
    ensurePolicyLinks();
    if (!isAcknowledged()) openNotice();
    return true;
  }

  window.PrivacyNotice = Object.freeze({ init, openNotice });
  window.addEventListener('cifro-privacy-ready', event => init(event.detail || window.CIFRO_PRIVACY));
  init(window.CIFRO_PRIVACY);
})();
