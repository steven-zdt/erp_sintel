/**
 * Feature: aviso de abonos bancarios pendientes de sincronizar con Cartera/CxP (auditoria bancos #1).
 *
 * Cuando una aplicacion o conciliacion bancaria no logra reflejarse en Cartera/CxP, el servidor deja una
 * SincronizacionBancaria PENDIENTE. Aqui se muestra un aviso con su conteo, el detalle y un boton para reintentar.
 * Todo texto del servidor se escribe con textContent (nunca innerHTML).
 * API: GET /api/v1/bancos/sincronizaciones/?estado=PENDIENTE, POST .../reintentar-todas/ y .../<uuid>/reintentar/
 */
(function (w, d) {
  'use strict';

  const API_SYNC = '/api/v1/bancos/sincronizaciones/';
  const el = (id) => d.getElementById(id);

  function texto(tag, clase, contenido) {
    const n = d.createElement(tag);
    if (clase) n.className = clase;
    n.textContent = contenido;
    return n;
  }

  function pintarDetalle(items) {
    const ul = el('bancos-sync-detalle');
    if (!ul) return;
    ul.replaceChildren();
    items.forEach((s) => {
      const li = d.createElement('li');
      li.className = 'd-flex justify-content-between align-items-start gap-2 py-1 border-top';
      const info = d.createElement('div');
      const monto = Number(s.monto).toLocaleString('es-CO', { style: 'currency', currency: 'COP', maximumFractionDigits: 0 });
      info.append(
        texto('strong', '', (s.operacion === 'ABONO' ? 'Abono ' : 'Reversa ') + monto + ' · factura ' + (s.factura_numero || s.factura_uuid)),
        texto('div', 'small text-muted', 'Intentos: ' + s.intentos + (s.ultimo_error ? ' · ' + s.ultimo_error : ''))
      );
      const btn = texto('button', 'btn btn-outline-secondary btn-sm flex-shrink-0', 'Reintentar');
      btn.type = 'button';
      btn.addEventListener('click', () => reintentar(API_SYNC + s.uuid + '/reintentar/', btn));
      const borrar = texto('button', 'btn btn-outline-danger btn-sm flex-shrink-0 solo-admin', 'Eliminar');
      borrar.type = 'button';
      borrar.addEventListener('click', async () => {
        if (await w.Sintel.Core.Eliminacion.confirmar(API_SYNC + s.uuid + '/', 'la sincronización pendiente')) {
          await actualizar();
        }
      });
      const acciones = d.createElement('div');
      acciones.className = 'd-flex gap-1 flex-shrink-0';
      acciones.append(btn, borrar);
      li.append(info, acciones);
      ul.appendChild(li);
    });
  }

  async function actualizar() {
    const aviso = el('bancos-sync-aviso');
    if (!aviso || !w.Sintel || !w.Sintel.Core || !w.Sintel.Core.Http) return;
    const r = await w.Sintel.Core.Http.get(API_SYNC + '?estado=PENDIENTE&page_size=50');
    if (!r.ok || !r.data) return;
    const items = r.data.results || r.data;
    const total = r.data.count !== undefined ? r.data.count : items.length;
    aviso.classList.toggle('d-none', total === 0);
    const resumen = el('bancos-sync-resumen');
    if (resumen) {
      resumen.textContent = total + (total === 1 ? ' movimiento bancario no se reflejó' : ' movimientos bancarios no se reflejaron')
        + ' en Cartera/Cuentas por pagar. El banco quedó bien; falta sincronizar el saldo de la factura.';
    }
    pintarDetalle(items);
  }

  async function reintentar(url, boton) {
    if (boton) boton.disabled = true;
    const r = await w.Sintel.Core.Http.post(url, {});
    if (boton) boton.disabled = false;
    const fb = w.SintelFeedback;
    if (fb) {
      if (!r.ok) fb.error('No se pudo reintentar la sincronización.');
      else if (r.data && r.data.pendientes > 0) fb.warning(r.data.pendientes + ' sigue(n) pendiente(s).');
      else if (r.data && r.data.resuelta === false) fb.warning('Sigue pendiente: revisa el detalle del error.');
      else fb.success('Sincronización resuelta.');
    }
    await actualizar();
  }

  function init() {
    const aviso = el('bancos-sync-aviso');
    if (!aviso || aviso.dataset.listo) return;
    aviso.dataset.listo = '1';
    el('bancos-sync-reintentar').addEventListener('click', (e) => reintentar(API_SYNC + 'reintentar-todas/', e.currentTarget));
    el('bancos-sync-ver').addEventListener('click', () => el('bancos-sync-detalle').classList.toggle('d-none'));
    d.addEventListener('shown.bs.tab', actualizar);
    d.addEventListener('bancos:sync-cambio', actualizar);
    setInterval(() => { if (!d.hidden) actualizar(); }, 60000); // los fallos aparecen aunque nadie cambie de pestaña
    actualizar();
  }

  w.Sintel = w.Sintel || {};
  w.Sintel.Bancos = w.Sintel.Bancos || {};
  w.Sintel.Bancos.SyncPendiente = { actualizar };

  if (d.readyState === 'loading') d.addEventListener('DOMContentLoaded', init);
  else init();
  d.addEventListener('htmx:afterSettle', init); // el modulo puede inyectarse con HTMX
})(window, document);
