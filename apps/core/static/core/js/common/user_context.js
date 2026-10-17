/**
 * Sintel.UserContext (mision Access Context, 2026-08-21) — cliente frontend
 * delgado del contexto de acceso del usuario. Cache de lectura de:
 *
 *   GET /api/v1/perfil/perfiles/me/     -- identidad, rol y permissions_context
 *
 * ERP single-tenant: no hay contexto organizacional (tenant/sede/area). Nunca
 * decide permisos por si mismo; el backend sigue siendo la autoridad.
 * Una sola carga inicial, cacheada en memoria hasta el proximo reload.
 */
(function (w, d) {
  'use strict';

  const STATES = Object.freeze({
    LOADING: 'loading',
    READY: 'ready',
    INCOMPLETE: 'incomplete',
    UNAUTHORIZED: 'unauthorized',
    ERROR: 'error',
  });

  let _state = STATES.LOADING;
  let _data = null;
  let _error = null;
  const _listeners = [];

  function _notify() {
    _listeners.splice(0).forEach((fn) => {
      try {
        fn(_state, _data);
      } catch (err) {
        console.error('[UserContext] Error en listener', err);
      }
    });
  }

  /**
   * Suscribe fn(state, data) cuando el contexto termine de resolverse
   * (READY, INCOMPLETE, UNAUTHORIZED o ERROR). Si ya esta resuelto, invoca
   * de inmediato -- evita condiciones de carrera con quien se suscribe tarde.
   */
  function onReady(fn) {
    if (_state !== STATES.LOADING) {
      fn(_state, _data);
      return;
    }
    _listeners.push(fn);
  }

  async function _fetchJson(url) {
    try {
      const resp = await fetch(url, { credentials: 'same-origin' });
      const data = resp.ok ? await resp.json() : null;
      return { status: resp.status, ok: resp.ok, data };
    } catch (err) {
      return { status: 0, ok: false, data: null };
    }
  }

  async function init() {
    _state = STATES.LOADING;
    _error = null;

    const meRes = await _fetchJson('/api/v1/perfil/perfiles/me/');

    if (meRes.status === 401 || meRes.status === 403) {
      _state = STATES.UNAUTHORIZED;
      _data = null;
      _notify();
      return;
    }

    if (!meRes.ok) {
      _state = STATES.ERROR;
      _error = 'No se pudo cargar el contexto del usuario.';
      _data = null;
      _notify();
      return;
    }

    const me = meRes.data || {};

    _data = {
      userId: me.user_id,
      nombre: me.user_full_name || me.user_email || '',
      email: me.user_email || '',
      cargo: me.cargo || '',
      avatarUrl: me.avatar_url || null,
      rol: me.rol,
      // Capacidades de gestion de usuarios (Perfil, no un permiso general de modulos)
      permissionsContext: me.permissions_context || {},
      configuracion: me.configuracion || {},
    };

    _state = _data.userId != null ? STATES.READY : STATES.INCOMPLETE;
    _notify();
  }

  function get() {
    return _data;
  }

  function getState() {
    return _state;
  }

  function getError() {
    return _error;
  }

  if (d.readyState === 'loading') {
    d.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  w.Sintel = w.Sintel || {};
  w.Sintel.Core = w.Sintel.Core || {};
  w.Sintel.Core.UserContext = { STATES, onReady, get, getState, getError, init };
})(window, document);
