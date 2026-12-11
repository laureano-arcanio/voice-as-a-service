/* Loader del chat web embebible (docs/features/CHAT_WEB.md).
 *
 *   <script src=".../widget.js" data-widget="TOKEN" async></script>
 *
 * JS plano, sin dependencias (Vite lo copia de web/public a dist/). Crea un iframe oculto con la pagina
 * del chat; la pagina contesta `ready` solo si su CSP frame-ancestors deja mostrarla en este sitio, y
 * recien ahi aparece la burbuja. Sin dominio permitido no se dibuja nada.
 * Mensajes: { source: 'atentina-chat', v: 1, type, ... }. Nunca se usa '*' como targetOrigin.
 */
(function () {
  'use strict';
  if (window.__atentinaChat) return; // doble carga del snippet: una sola burbuja
  window.__atentinaChat = true;

  var SOURCE = 'atentina-chat';
  var VERSION = 1;
  var DEFAULT_COLOR = '#0f766e';

  var script = document.currentScript || document.querySelector('script[data-widget]');
  if (!script) return;
  var token = script.getAttribute('data-widget');
  if (!token) return;

  var pageUrl;
  var chatOrigin;
  try {
    pageUrl = new URL('w/' + encodeURIComponent(token), script.src).href;
    chatOrigin = new URL(pageUrl).origin;
  } catch (error) {
    return;
  }

  var iframe = null;
  var bubble = null;
  var state = { open: false, side: 'right', color: DEFAULT_COLOR };

  function css(el, styles) {
    Object.keys(styles).forEach(function (name) {
      el.style.setProperty(name, styles[name]);
    });
  }

  function send(message) {
    if (iframe && iframe.contentWindow) iframe.contentWindow.postMessage(message, chatOrigin);
  }

  function layout() {
    if (!iframe) return;
    var small = window.matchMedia('(max-width: 480px)').matches;
    var side = state.side === 'left' ? 'left' : 'right';
    var other = side === 'left' ? 'right' : 'left';
    if (small) {
      css(iframe, {
        top: '0',
        left: '0',
        right: '0',
        bottom: '0',
        width: '100%',
        height: '100%',
        'border-radius': '0',
      });
    } else {
      var place = { bottom: '88px', width: '380px', height: '600px', 'max-height': 'calc(100vh - 108px)',
        'border-radius': '16px' };
      place[side] = '20px';
      place[other] = 'auto';
      css(iframe, place);
    }
    css(iframe, { display: state.open ? 'block' : 'none' });
    if (bubble) {
      css(bubble, { display: state.open && small ? 'none' : 'flex' });
    }
  }

  function setOpen(open) {
    state.open = open;
    layout();
    if (open) send({ source: SOURCE, v: VERSION, type: 'open' });
  }

  function toggle() {
    setOpen(!state.open);
  }

  function drawBubble(ready) {
    state.color = /^#[0-9a-f]{6}$/i.test(ready.color || '') ? ready.color : DEFAULT_COLOR;
    state.side = ready.position === 'left' ? 'left' : 'right';
    if (!bubble) {
      bubble = document.createElement('button');
      bubble.type = 'button';
      var ns = 'http://www.w3.org/2000/svg';
      var svg = document.createElementNS(ns, 'svg');
      svg.setAttribute('viewBox', '0 0 24 24');
      svg.setAttribute('aria-hidden', 'true');
      css(svg, { width: '26px', height: '26px', fill: '#ffffff' });
      var path = document.createElementNS(ns, 'path');
      path.setAttribute('d', 'M4 4h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z');
      svg.appendChild(path);
      bubble.appendChild(svg);
      bubble.addEventListener('click', toggle);
      css(bubble, {
        position: 'fixed',
        'z-index': '2147483001',
        bottom: '20px',
        width: '56px',
        height: '56px',
        border: '0',
        'border-radius': '50%',
        'box-shadow': '0 6px 20px rgba(0,0,0,.26)',
        cursor: 'pointer',
        display: 'flex',
        'align-items': 'center',
        'justify-content': 'center',
        padding: '0',
      });
      document.body.appendChild(bubble);
    }
    var title = ready.title || 'Abrir el chat';
    bubble.setAttribute('aria-label', title);
    bubble.title = title;
    bubble.style.setProperty('background-color', state.color);
    bubble.style.setProperty('left', state.side === 'left' ? '20px' : 'auto');
    bubble.style.setProperty('right', state.side === 'right' ? '20px' : 'auto');
    layout();
  }

  function start() {
    iframe = document.createElement('iframe');
    iframe.title = 'Chat';
    iframe.setAttribute('allow', 'clipboard-write');
    css(iframe, {
      position: 'fixed',
      'z-index': '2147483000',
      border: '0',
      background: '#ffffff',
      'box-shadow': '0 8px 32px rgba(0,0,0,.24)',
      display: 'none',
      overflow: 'hidden',
    });
    iframe.addEventListener('load', function () {
      // El primer load puede ser el about:blank que hereda el origen del sitio (no es la pagina):
      // postearle con el targetOrigin del chat daria un aviso. Si ya navego, el acceso lanza.
      try {
        if (iframe.contentWindow && iframe.contentWindow.location.href === 'about:blank') return;
      } catch (error) {
        /* cross-origin: ya es la pagina del chat */
      }
      send({ source: SOURCE, v: VERSION, type: 'init', page: location.origin + location.pathname });
    });
    // El src queda puesto antes de insertarlo: empieza a navegar apenas entra al DOM.
    iframe.src = pageUrl;
    document.body.appendChild(iframe);

    window.addEventListener('message', function (event) {
      if (event.origin !== chatOrigin) return;
      if (!iframe || event.source !== iframe.contentWindow) return;
      var data = event.data;
      if (!data || data.source !== SOURCE || data.v !== VERSION) return;
      if (data.type === 'ready') drawBubble(data);
      else if (data.type === 'close') setOpen(false);
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && state.open) setOpen(false);
    });
    window.addEventListener('resize', layout);
  }

  if (document.body) start();
  else document.addEventListener('DOMContentLoaded', start);
})();
