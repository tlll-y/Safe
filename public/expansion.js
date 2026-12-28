/* Front-end expansion: data-driven source modal and agreed content modules. */
(() => {
  'use strict';

  const content = window.CIFRO_CONTENT || {};
  let returnFocus = null;
  let dialog = null;

  function closeSources() {
    if (!dialog || dialog.hidden) return;
    dialog.hidden = true;
    document.body.classList.remove('source-dialog-open');
    returnFocus?.focus();
    returnFocus = null;
  }

  function focusableElements() {
    return [...dialog.querySelectorAll('button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])')];
  }

  function openSources() {
    if (!dialog) return;
    returnFocus = document.activeElement;
    dialog.hidden = false;
    document.body.classList.add('source-dialog-open');
    dialog.querySelector('[data-source-close]')?.focus();
  }

  function makeSourceItem(source) {
    const item = document.createElement('li');
    const publisher = document.createElement('span');
    publisher.className = 'source-publisher';
    publisher.textContent = source.publisher || '';
    item.append(publisher);

    const rawUrl = String(source.url || '');
    let validUrl = '';
    try {
      const parsed = new URL(rawUrl, location.href);
      if (parsed.protocol === 'https:' || parsed.protocol === 'http:') validUrl = parsed.href;
    } catch {}

    if (validUrl) {
      const link = document.createElement('a');
      link.href = validUrl;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.textContent = `${source.title || rawUrl} ↗`;
      item.append(link);
    } else {
      const title = document.createElement('span');
      title.textContent = source.title || rawUrl;
      item.append(title);
    }
    return item;
  }

  function buildSourceDialog() {
    if (dialog) return dialog;
    dialog = document.createElement('div');
    dialog.id = 'sourceDialog';
    dialog.className = 'source-dialog';
    dialog.hidden = true;
    dialog.setAttribute('role', 'dialog');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-labelledby', 'sourceDialogTitle');

    const panel = document.createElement('section');
    panel.className = 'source-dialog-panel';
    const header = document.createElement('header');
    header.className = 'source-dialog-header';
    const title = document.createElement('h2');
    title.id = 'sourceDialogTitle';
    title.textContent = 'Источники';
    const close = document.createElement('button');
    close.type = 'button';
    close.dataset.sourceClose = 'true';
    close.className = 'source-dialog-close';
    close.setAttribute('aria-label', 'Закрыть список источников');
    close.textContent = 'Закрыть ×';
    header.append(title, close);

    const description = document.createElement('p');
    description.textContent = 'Официальные материалы, использованные в памятках и разборах.';
    const list = document.createElement('ol');
    list.className = 'source-dialog-list';
    const sources = Array.isArray(content.sources) ? content.sources : [];
    sources.forEach(source => list.append(makeSourceItem(source)));
    if (!sources.length) {
      const empty = document.createElement('li');
      empty.textContent = 'Список источников пока недоступен.';
      list.append(empty);
    }

    panel.append(header, description, list);
    dialog.append(panel);
    document.body.append(dialog);

    close.addEventListener('click', closeSources);
    dialog.addEventListener('click', event => {
      if (event.target === dialog) closeSources();
    });
    dialog.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeSources();
        return;
      }
      if (event.key !== 'Tab') return;
      const focusable = focusableElements();
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
    return dialog;
  }

  buildSourceDialog();
  document.addEventListener('click', event => {
    if (event.target.closest('[data-source-open]')) openSources();
  });
})();

/* Agreed seven-card catalogue, scenarios, materials and one-at-a-time quiz. */
(() => {
  'use strict';

  const data = window.CIFRO_CONTENT || {};
  const page = document.querySelector('#page');
  const cardIds = ['phone', 'delivery', 'university', 'family', 'phishing', 'sms', 'lottery'];
  const aliases = { links: 'delivery', jobs: 'phishing' };
  const icons = {
    phone: '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.8 19.8 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.12 4.2 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.12.96.36 1.9.7 2.8a2 2 0 0 1-.45 2.11L8.1 9.9a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.9.34 1.84.58 2.8.7a2 2 0 0 1 1.72 2.04z"/>' ,
    delivery: '<path d="m3 7 9-4 9 4-9 4-9-4Z"/><path d="M3 7v10l9 4 9-4V7M12 11v10M7.5 5l9 4"/>',
    university: '<path d="m3 10 9-6 9 6M5 10v9m4-9v9m6-9v9m4-9v9M3 21h18M2 10h20"/>',
    family: '<path d="M21 11.5a8.4 8.4 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.4 8.4 0 0 1-3.8-.9L3 21l1.9-5.7a8.4 8.4 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.4 8.4 0 0 1 3.8-.9h.5a8.5 8.5 0 0 1 8 8v.5Z"/>',
    phishing: '<path d="M10 13a5 5 0 0 0 7.1 0l3-3A5 5 0 0 0 13 2.9l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.1 0l-3 3A5 5 0 0 0 11 21.1l1.7-1.7"/>',
    sms: '<path d="M21 15a4 4 0 0 1-4 4H7l-4 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4z"/><path d="M8 9h8M8 13h6"/>',
    lottery: '<path d="M4 4h16v5a3 3 0 0 0 0 6v5H4v-5a3 3 0 0 0 0-6V4Z"/><path d="M12 8v1m0 3v1m0 3v1"/>'
  };
  const iconSvg = id => `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">${icons[id] || icons.phone}</svg>`;
  const cards = [
    { id: 'phone', title: 'Звонок из банка', icon: iconSvg('phone'), voice: true },
    { id: 'delivery', title: 'Звонок о доставке', icon: iconSvg('delivery'), voice: true },
    { id: 'university', title: 'Звонок из университета', icon: iconSvg('university'), voice: true },
    { id: 'family', title: 'Сообщение от близкого', icon: iconSvg('family') },
    { id: 'phishing', title: 'Фишинговые ссылки', icon: iconSvg('phishing') },
    { id: 'sms', title: 'Сообщение от госслужбы', icon: iconSvg('sms') },
    { id: 'lottery', title: 'Выигрыш в лотерее', icon: iconSvg('lottery') }
  ];
  const callInfo = {
    phone: {
      scenario: 'bank',
      contact: '«Служба безопасности»'
    },
    delivery: {
      scenario: 'delivery',
      contact: '«Служба доставки»'
    },
    university: {
      scenario: 'university',
      contact: '«Дирекция университета»'
    }
  };

  const h = value => String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[char]);
  const list = value => Array.isArray(value) ? value : value ? [value] : [];
  const normalize = id => aliases[id] || id;
  const materialFor = id => data.materials?.[normalize(id)] || null;

  Object.assign(schemes, {
    phone: { ...schemes.phone, name: cards[0].title, icon: cards[0].icon, subtitle: 'Подозрительная просьба от человека, который представляется сотрудником банка.' },
    delivery: { name: cards[1].title, icon: cards[1].icon, subtitle: 'Код для получения посылки и проверка заказа.' },
    university: { name: cards[2].title, icon: cards[2].icon, subtitle: 'Обновление данных студента и просьба назвать SMS-код.' },
    family: { ...schemes.family, name: cards[3].title, icon: cards[3].icon },
    phishing: {
      ...schemes.links,
      name: cards[4].title,
      icon: cards[4].icon,
      subtitle: 'Неожиданное сообщение о доставке, срочная оплата и ссылка на неизвестный домен.',
      protect: 'Не открывайте ссылки из сообщения и не сообщайте данные. Проверьте заказ самостоятельно в официальном приложении или на официальном сайте службы доставки.'
    },
    sms: { ...schemes.sms, name: cards[5].title, icon: cards[5].icon },
    lottery: {
      name: cards[6].title,
      icon: cards[6].icon,
      subtitle: 'Неожиданный выигрыш, комиссия и запрос кода.',
      protect: 'Не переводите предоплату за приз и не сообщайте данные карты или коды; проверьте розыгрыш на официальном сайте организатора.'
    }
  });
  schemes.links = schemes.delivery;
  schemes.jobs = schemes.phishing;

  scripts.delivery = {
    name: cards[1].title, kind: 'call', who: 'Служба доставки', stages: []
  };
  scripts.university = {
    name: cards[2].title, kind: 'call', who: 'Дирекция университета', stages: []
  };
  scripts.family.name = cards[3].title;
  scripts.family.who = 'Близкий человек · новый номер';
  scripts.sms.name = cards[5].title;
  scripts.sms.who = 'Госслужба';
  scripts.lottery = {
    name: cards[6].title,
    kind: 'chat',
    who: 'Организатор розыгрыша',
    stages: [
      ['Поздравляем! Вы выиграли крупный приз в розыгрыше. Чтобы подтвердить получение, ответьте на сообщение.', 'Неожиданный выигрыш стоит проверить независимо.', [['Уточню, где и когда проходил розыгрыш', 1], ['Сразу сообщу данные для доставки', -2], ['Открою ссылку и посмотрю условия', -1]]],
      ['Ваш номер выбран случайно. Победителей объявят после подтверждения данных.', 'Заявление о победе само по себе ничего не подтверждает.', [['Найду официальные правила розыгрыша самостоятельно', 2], ['Поверю сообщению и продолжу', -1], ['Попрошу прислать ссылку', 0]]],
      ['Осталось оплатить небольшую комиссию за оформление приза.', 'Требование оплаты для получения неожиданного выигрыша — тревожный признак.', [['Откажусь платить и проверю организатора', 2], ['Переведу комиссию', -2], ['Уточню, за что именно платёж', 1]]],
      ['Для подтверждения перевода приза назовите код из SMS.', 'Коды из SMS нельзя сообщать собеседнику.', [['Не буду сообщать код', 2], ['Назову код, чтобы получить приз', -2], ['Сначала уточню, кто отправил сообщение', 1]]],
      ['Предложение действует только десять минут. После этого приз перейдёт другому.', 'Срочность мешает проверить источник и условия.', [['Возьму время на независимую проверку', 2], ['Потороплюсь, чтобы не потерять приз', -2], ['Попрошу продлить срок', 1]]],
      ['Не рассказывайте никому о выигрыше до завершения оформления.', 'Просьба хранить всё в тайне усиливает давление.', [['Обсужу сообщение с близким человеком', 2], ['Сохраню это в тайне', -1], ['Прекращу переписку', 2]]],
      ['Вы готовы завершить оформление?', 'Неожиданный приз безопаснее проверить через официальный сайт организатора.', [['Не буду платить и сообщать коды; проверю организатора самостоятельно', 2], ['Оплачу комиссию и назову код', -2], ['Закрою сообщение и не буду продолжать', 2]]]
    ]
  };
  scripts.phishing = {
    name: cards[4].title,
    kind: 'chat',
    who: 'Служба доставки · сообщение',
    stages: [
      ['Здравствуйте. Это служба доставки. Для Вас оформлена посылка. Проверьте статус: delivery-confirm.invalid', 'Неожиданное сообщение и незнакомый домен не подтверждают наличие заказа.', [['Проверю заказ в официальном приложении', 2], ['Перейду по адресу из сообщения', -2], ['Уточню отправителя и номер заказа', 1]]],
      ['Чтобы посылка пришла сегодня, оплатите 49 ₽ до 18:00.', 'Небольшая сумма и короткий срок подталкивают действовать быстро.', [['Самостоятельно проверю заказ и платёж', 2], ['Оплачу по присланному адресу', -2], ['Уточню, за что именно платёж', 0]]],
      ['Могу помочь с оформлением оплаты здесь. Напишите номер карты и срок действия.', 'Для проверки доставки не нужно сообщать данные карты в чате.', [['Не буду отправлять данные карты', 2], ['Напишу данные карты', -2], ['Уточню, где проверить статус заказа', 1]]],
      ['Для подтверждения оплаты понадобится код из SMS. Пришлите его в ответ.', 'Код из SMS может подтверждать действие в банке или другом сервисе.', [['Не сообщу код и проверю информацию самостоятельно', 2], ['Отправлю код в чате', -2], ['Уточню, от какого сервиса пришло SMS', 1]]],
      ['Это обычная процедура. Курьер уже направляется к Вам, не задерживайте доставку.', 'Ссылка и слова собеседника сами по себе не подтверждают его связь со службой доставки.', [['Проверю заказ через официальный канал', 2], ['Продолжу по инструкции из сообщения', -2], ['Уточню, где найти официальный статус заказа', 1]]],
      ['Если не завершить оформление сейчас, посылка может вернуться отправителю.', 'Последствия и срочность создают давление и мешают независимой проверке.', [['Возьму время и проверю информацию самостоятельно', 2], ['Потороплюсь, чтобы не потерять посылку', -2], ['Уточню, сколько времени у меня есть', 0]]],
      ['Остался последний шаг: откройте адрес из сообщения и завершите оформление.', 'Безопаснее закрыть сообщение и проверить заказ отдельно, не переходя по присланному адресу.', [['Закрою сообщение и проверю заказ в официальном приложении', 2], ['Открою адрес и выполню просьбу', -2], ['Спрошу, почему нельзя закончить позже', 0]]]
    ]
  };
  // Each prepared choice has an explicit response; never infer a person's
  // doubts from their score or discard the incoming half of the conversation.
  const chatResponses = {
    family: [
      ['Телефон сломался, поэтому пишу отсюда.', 'По старому номеру сейчас не отвечу: телефон сломался.', 'Кота зовут как обычно, я сейчас не могу отвлекаться.'],
      ['Сейчас не получается созвониться, я не одна.', 'Реквизиты пришлю следующим сообщением.', 'Спасибо, что помогаешь. Реквизиты сейчас пришлю.'],
      ['По старому номеру сейчас не отвечу, я же без телефона.', 'Хорошо, тогда напишу здесь, куда перевести.', 'Не получается записать голосовое: рядом люди.'],
      ['Это карта знакомой: моя сейчас недоступна.', 'Спасибо, я жду перевод. Напиши, когда отправишь.', 'Понимаю, ты хочешь сначала услышать меня. Сейчас я могу только писать.'],
      ['Понимаю, что ты переживаешь и хочешь убедиться.', 'Спасибо, что согласилась помочь.', 'Видео сейчас не получится, я не одна.'],
      ['Ты хочешь проверить по знакомому номеру, я поняла.', 'Срочно понадобились деньги, подробно объясню позже.', 'Напиши, когда будешь готова к переводу.']
    ],
    phishing: [
      ['В приложении статус может обновиться позже.', 'По этому адресу предлагают оформить получение.', 'Я пишу как служба доставки; сведения о заказе предлагаю посмотреть по присланному адресу.'],
      ['Вы хотите проверить платёж отдельно, я поняла.', 'Вы согласились оплатить оформление.', 'Платёж называют сбором за оформление доставки.'],
      ['Вы не хотите отправлять реквизиты в чате, я поняла.', 'Вы согласились указать данные карты.', 'Статус предлагаю посмотреть по адресу из первого сообщения.'],
      ['Вы отказались сообщать код, я услышала.', 'Вы согласились передать код в переписке.', 'Проверьте название отправителя в самом SMS: здесь я его подтвердить не могу.'],
      ['Вы хотите проверить всё через другой канал.', 'Вы решили продолжить оформление здесь.', 'Официальный статус можно искать отдельно; я предлагаю продолжить по присланному адресу.'],
      ['Вы берёте время на самостоятельную проверку.', 'Вы хотите успеть получить посылку сегодня.', 'В сообщении указан срок до конца дня.']
    ],
    lottery: [
      ['По нашему сообщению это розыгрыш среди номеров, отдельную заявку подавать не нужно.', 'Вы согласились оформить получение приза.', 'Условия предлагаю уточнить здесь в переписке.'],
      ['Вы хотите найти правила самостоятельно, я поняла.', 'Хорошо, продолжим оформление.', 'Адрес здесь не отправляю; сначала поясню условия получения.'],
      ['Вы отказались платить комиссию, я услышала.', 'Вы согласились оплатить комиссию.', 'Комиссию называют платой за оформление и отправку приза.'],
      ['Вы отказались сообщать код, я поняла.', 'Вы согласились назвать код для оформления.', 'Вы хотите проверить отправителя SMS, я поняла.'],
      ['Вы хотите взять время на проверку.', 'Вы решили поторопиться с оформлением.', 'По условиям из сообщения продлить срок не предлагают.'],
      ['Вы решили обсудить сообщение с близким человеком.', 'Вы согласились пока не рассказывать о переписке.', 'Вы хотите прекратить переписку, я услышала.']
    ],
    sms: [
      ['Вы хотите самостоятельно проверить задолженность.', 'Вы решили открыть адрес из сообщения.', 'Вы согласились оплатить по этому уведомлению.'],
      ['Вы хотите сравнить адрес с официальным.', 'Оформление показалось Вам знакомым.', 'Вы отказались открывать адрес, я поняла.'],
      ['Вы не будете вводить настоящие данные.', 'Вы готовы заполнить форму условными сведениями.', 'Вы согласились заполнить форму настоящими данными.'],
      ['Вы отказались вводить код, я услышала.', 'Вы согласились сообщить код.', 'Вы решили самостоятельно открыть официальный сервис.'],
      ['Вы хотите проверить сведения независимо.', 'Вы согласились оплатить из-за указанного срока.', 'Вы просите документы и откладываете решение.'],
      ['Вы отказались отправлять документ.', 'Вы готовы отправить условное изображение.', 'Вы хотите проверить организацию через другой канал.']
    ]
  };
  const originalAdaptiveLine = adaptiveLine;
  adaptiveLine = function () {
    if (!chatResponses[story?.id]) return originalAdaptiveLine();
    const stage = scripts[story.id].stages[story.index];
    if (!story.index) return stage[0];
    const previous = story.choices.at(-1);
    const acknowledgment = chatResponses[story.id][story.index - 1]?.[previous?.choiceIndex] || '';
    let message = stage[0];
    // The guilt line presupposed a refusal even when the user had just agreed.
    if (story.id === 'family' && story.index === 4) {
      message = previous?.score < 0
        ? 'Пожалуйста, напиши, когда отправишь. Очень рассчитываю на тебя.'
        : 'Я очень рассчитываю на твою помощь. Мне сейчас тяжело всё объяснять.';
    }
    return [acknowledgment, message].filter(Boolean).join(' ');
  };
  const originalNextStoryChoice = nextStoryChoice;
  nextStoryChoice = function (choiceIndex) {
    if (!chatResponses[story?.id]) return originalNextStoryChoice(choiceIndex);
    const stage = scripts[story.id].stages[story.index];
    const option = stage[2][choiceIndex];
    if (!option || story.ended) return;
    story.history.push({ role: 'agent', text: adaptiveLine() });
    story.history.push({ role: 'self', text: option[0] });
    story.score += option[1];
    story.choices.push({ stage: story.index, choiceIndex, answer: option[0], score: option[1], lesson: stage[1] });
    if (story.index === scripts[story.id].stages.length - 1) story.ended = true;
    else {
      story.index++;
      story.branch = 'Переписка продолжается';
    }
    renderStory();
  };
  scripts.links = scripts.delivery;
  scripts.jobs = scripts.phishing;

  function catalogue() {
    return shellHeading('Схемы мошенничества', 'Выберите ситуацию, чтобы посмотреть сообщение или принять звонок.') + `
      <section class="shell section"><div class="scheme-grid expansion-catalogue">
        ${cards.map((card, index) => {
          const scheme = schemes[card.id];
          const detail = materialFor(card.id);
          return `<article class="scheme-card rich-card reveal" style="--tone:${['#73bafe','#66e6d0','#ba97ff','#f8a7bc','#ffb288','#75c5d0','#d1b1f2'][index]}">
            <div class="scheme-visual">${card.icon}</div>
            <span class="mini-badge">РАЗБОР 0${index + 1}</span>
            <h3>${h(card.title)}</h3>
            <p>${h(scheme?.subtitle || detail?.intro || '')}</p>
            <div class="scheme-buttons">
              <a class="btn small" href="#/sim/${card.id}">${card.voice ? 'Принять звонок ↗' : 'Посмотреть сообщение ↗'}</a>
              <a class="btn secondary small" href="#/material/${card.id}">Материалы →</a>
            </div>
          </article>`;
        }).join('')}
      </div><div class="catalogue-source-link"><button type="button" class="btn secondary" data-source-open>Источники ↗</button></div></section>`;
  }

  function scenarioNavigation(id, extraClass = '') {
    const canonical = normalize(id);
    return `<nav class="scenario-navigation ${extraClass}" aria-label="Навигация по ситуации">
      <a class="btn secondary" href="#/material/${canonical}">Материалы</a>
      <a class="btn" href="#/schemes">К другим историям</a>
    </nav>`;
  }

  function renderMaterial(id) {
    const canonical = normalize(id);
    const material = materialFor(canonical);
    if (!material) return shellHeading('Материалы', 'Памятка не найдена.') + '<section class="shell section"></section>';
    return shellHeading(material.title, 'Короткая памятка: признаки, безопасные действия и что делать после происшествия.') + `
      <section class="shell detail-wrap expansion-material">
        <article class="content-card">
          <p class="expansion-intro">${h(material.intro)}</p>
          ${material.sourceNote ? `<p class="note">${h(material.sourceNote)}</p>` : ''}
          <div class="two-col">
            <section><h3>На что обратить внимание</h3><ul>${list(material.signs).map(item => `<li>${h(item)}</li>`).join('')}</ul></section>
            <section><h3>Как действовать</h3><ul>${list(material.actions).map(item => `<li>${h(item)}</li>`).join('')}</ul></section>
          </div>
          <section><h3>Если это уже произошло</h3><ul>${list(material.after).map(item => `<li>${h(item)}</li>`).join('')}</ul></section>
          <div class="actions"><a class="btn" href="#/sim/${canonical}">Открыть ситуацию ↗</a><a class="btn secondary" href="#/schemes">К другим историям</a></div>
        </article>
      </section>`;
  }

  const originalSimStart = simStart;
  simStart = function (id) {
    if (id === 'phone-choice') id = 'phone';
    const canonical = normalize(id);
    return originalSimStart(scripts[canonical] ? canonical : 'phone');
  };
  const originalRenderStory = renderStory;
  renderStory = function () {
    if (callInfo[story?.id]) return renderVoiceCall();
    const keepPosition = Boolean(page.querySelector('#storyMessages') && !story?.ended && story?.index > 0);
    const pageTop = window.scrollY;
    originalRenderStory();
    if (story?.id === 'phishing' && !story.ended) {
      page.querySelector('.sim-layout')?.classList.add('phishing-chat-layout');
      const intro = page.querySelector('.page-heading p');
      if (intro) intro.textContent = 'Прочитайте сообщения и выбирайте, как ответить.';
    }
    appendStoryNavigation(story?.id, Boolean(story?.ended));
    if (!story?.ended && chatResponses[story?.id]) {
      const messages = page.querySelector('#storyMessages');
      if (messages) messages.scrollTop = messages.scrollHeight;
      if (keepPosition) window.scrollTo({ top: pageTop, behavior: 'instant' });
    }
  };

  function appendStoryNavigation(id, finished) {
    if (!id) return;
    if (finished) {
      const results = page.querySelector('.result-grid');
      if (results && !page.querySelector('.scenario-navigation')) {
        results.querySelector('.actions a[href="#/schemes"]')?.remove();
        results.insertAdjacentHTML('afterend', scenarioNavigation(id, 'scenario-navigation-result'));
      }
      return;
    }
    const side = page.querySelector('.sim-side');
    if (side && !side.querySelector('.scenario-navigation')) {
      side.querySelector('.actions a.back')?.remove();
      side.insertAdjacentHTML('beforeend', scenarioNavigation(id));
    }
  }

  function renderVoiceCall() {
    const info = callInfo[story.id];
    page.innerHTML = shellHeading(scripts[story.id].name, 'Выслушайте собеседника и решите, как ответить. Разговор можно завершить в любой момент.') + `
      <section class="sim-dark"><div class="shell sim-layout voice-call-layout">
        <div class="sim-device-area">
          <div class="phone-device phone-active">
            <div class="phone-status"><span>9:41</span><svg class="phone-status-signal" viewBox="0 0 24 16" aria-hidden="true"><path d="M3 13h2M8 10h2m3-3h2m3-3h2"/></svg></div>
            <div class="phone-call-top">
              <div class="phone-avatar"><svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.8 19.8 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.12 4.2 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.12.96.36 1.9.7 2.8a2 2 0 0 1-.45 2.11L8.1 9.9a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.9.34 1.84.58 2.8.7a2 2 0 0 1 1.72 2.04z"/></svg></div>
              <small data-call-state>Входящий звонок</small>
              <h3>${h(info.contact)}</h3>
              <span class="call-sub">Неизвестный номер</span>
            </div>
            <div class="phone-incoming">Вам звонит представитель организации</div>
            <div id="voiceTrainingHost"></div>
            <div class="phone-actions">
              <button id="acceptVoiceCall" class="call-accept" type="button"><svg class="phone-action-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.8 19.8 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.12 4.2 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.12.96.36 1.9.7 2.8a2 2 0 0 1-.45 2.11L8.1 9.9a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.9.34 1.84.58 2.8.7a2 2 0 0 1 1.72 2.04z"/></svg><span>Принять звонок</span></button>
              <button id="rejectVoiceCall" class="call-reject" type="button"><svg class="phone-action-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m18 6-12 12M6 6l12 12"/></svg><span>Отклонить</span></button>
            </div>
          </div>
        </div>
        <aside class="sim-side voice-call-instructions">
          <div class="vt-call-instructions">
            <p>Представление собеседника не подтверждает его личность. Не сообщайте коды, пароли или реквизиты.</p>
            ${scenarioNavigation(story.id)}
          </div>
        </aside>
      </div></section>`;

    const accept = document.querySelector('#acceptVoiceCall');
    const reject = document.querySelector('#rejectVoiceCall');
    accept.onclick = () => window.VoiceTraining?.showConsent(info.scenario);
    reject.onclick = () => window.VoiceTraining?.endWithoutConnection(info.scenario);
  }

  window.addEventListener('voice-training-accepted', event => {
    if (!callInfo[story?.id] || callInfo[story.id].scenario !== event.detail?.scenario) return;
    const state = document.querySelector('[data-call-state]');
    if (state) state.textContent = 'Идёт звонок';
  });

  function quizMarkup() {
    const questions = Array.isArray(data.quiz) ? data.quiz : [];
    return `<section class="content-card expansion-quiz" id="dropQuiz" aria-live="polite"></section>`;
  }
  let quizIndex = 0;
  let quizAnswers = [];

  function renderDropQuiz() {
    const host = document.querySelector('#dropQuiz');
    const questions = Array.isArray(data.quiz) ? data.quiz : [];
    if (!host) return;
    if (!questions.length) {
      host.innerHTML = '<h2>Проверьте себя</h2><p>Вопросы пока недоступны.</p>';
      return;
    }
    if (quizIndex >= questions.length) {
      const correct = questions.reduce((sum, question, index) => sum + Number(quizAnswers[index] === question.answer), 0);
      const percentage = Math.max(0, Math.min(100, Math.round(correct / questions.length * 100)));
      host.innerHTML = `<span class="mini-badge">ИТОГ</span><h2>Разбор семи ситуаций завершён</h2><p>Оценка: <b>${percentage} / 100</b>. Правильных ответов: <b>${correct} из ${questions.length}</b>. Ошибки показывают, какие признаки стоит проверить ещё раз.</p><ol class="drop-quiz-results">${questions.map((question, index) => `<li><b>${h(question.title)}</b><p>${quizAnswers[index] === question.answer ? 'Ваш ответ безопасен.' : `Выберите безопасный ответ: ${h(question.options[question.answer])}`}</p><p>${h(question.explanation)}</p></li>`).join('')}</ol><button type="button" class="btn" data-quiz-restart>Начать заново ↻</button>`;
      host.querySelector('[data-quiz-restart]').onclick = () => {
        quizIndex = 0;
        quizAnswers = [];
        renderDropQuiz();
      };
      return;
    }

    const question = questions[quizIndex];
    const chosen = quizAnswers[quizIndex];
    const answered = Number.isInteger(chosen);
    const correct = answered && chosen === question.answer;
    host.innerHTML = `<span class="mini-badge">СИТУАЦИЯ ${quizIndex + 1} / ${questions.length}</span>
      <div class="quiz-progress" aria-label="Вопрос ${quizIndex + 1} из ${questions.length}"><i style="width:${(quizIndex + 1) / questions.length * 100}%"></i></div>
      <h2>${h(question.title)}</h2><p>${h(question.question)}</p>
      <div class="expansion-quiz-options">${question.options.map((option, index) => `<button type="button" data-quiz-answer="${index}" aria-pressed="${answered && chosen === index}">${h(option)}</button>`).join('')}</div>
      ${answered ? `<div class="feedback ${correct ? '' : 'bad'}"><b>${correct ? 'Безопасный выбор' : 'На что обратить внимание'}</b><p>${h(question.explanation)}</p></div><button type="button" class="btn" data-quiz-next>${quizIndex + 1 === questions.length ? 'Посмотреть итог →' : 'Следующая ситуация →'}</button>` : ''}`;
    host.querySelectorAll('[data-quiz-answer]').forEach(button => {
      button.onclick = () => {
        if (answered) return;
        quizAnswers[quizIndex] = Number(button.dataset.quizAnswer);
        renderDropQuiz();
      };
    });
    host.querySelector('[data-quiz-next]')?.addEventListener('click', () => {
      quizIndex++;
      renderDropQuiz();
    });
  }

  const originalDropPage = dropPage;
  const originalMaterial = material;
  schemeList = catalogue;
  material = renderMaterial;
  dropPage = function () {
    return originalDropPage();
  };

  bindRoute = function (scroll = true) {
    window.VoiceTraining?.cancel();
    stopVoice();
    const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean);
    const route = parts[0] || 'home';

    if (route === 'home') {
      page.innerHTML = home();
      setupCounters();
    } else if (route === 'schemes') {
      page.innerHTML = catalogue();
    } else if (route === 'material') {
      page.innerHTML = renderMaterial(parts[1] || 'phone');
    } else if (route === 'sim') {
      simStart(parts[1] || 'phone');
    } else if (route === 'analyze') {
      page.innerHTML = analyzePage();
      setupAnalyze();
    } else if (route === 'drop') {
      page.innerHTML = dropPage();
      const oldQuiz = page.querySelector('#quiz');
      if (oldQuiz) oldQuiz.outerHTML = quizMarkup();
      quizIndex = 0;
      quizAnswers = [];
      renderDropQuiz();
      if (typeof bindDropLabs === 'function') bindDropLabs();
    } else {
      page.innerHTML = home();
      setupCounters();
    }

    document.querySelectorAll('[data-nav]').forEach(link => {
      link.classList.toggle('active', link.dataset.nav === route);
    });
    document.querySelector('#navlinks')?.classList.remove('show');
    document.querySelector('#menuBtn')?.setAttribute('aria-expanded', 'false');
    document.title = `Цифрощит — ${document.querySelector('#page h1')?.textContent || 'Цифровая безопасность'}`;
    if (scroll) window.scrollTo({ top: 0, behavior: 'instant' });
    if (typeof setupReveal === 'function') setupReveal();
  };

  bindRoute(false);
  void originalMaterial;
  void cardIds;
})();
