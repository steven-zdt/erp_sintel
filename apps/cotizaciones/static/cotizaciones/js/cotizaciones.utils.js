/**
 * cotizaciones.utils.js - Funciones puras de formateo y validacion v2.61.8
 * Namespace: window.Sintel.Cotizaciones.utils
 */
(function (w) {
  'use strict';

  w.Sintel = w.Sintel || {};
  w.Sintel.Cotizaciones = w.Sintel.Cotizaciones || {};

  w.Sintel.Cotizaciones.utils = {
    parseFloatSafe: function (val) {
      var f = parseFloat(val);
      return isNaN(f) ? 0 : f;
    },
    fmtMoney: function (v) {
      var num = parseFloat(v) || 0;
      // T-1/T-2: delega a la SSoT de formateo de moneda (dom-utils.js).
      if (w.DOMUtils && typeof w.DOMUtils.formatCurrency === 'function') {
        return w.DOMUtils.formatCurrency(num, { minimumFractionDigits: 0, maximumFractionDigits: 0 });
      }
      return new Intl.NumberFormat('en-US', {
        style: 'currency',
        currency: 'USD',
        minimumFractionDigits: 0,
        maximumFractionDigits: 0
      }).format(num);
    },
    formatDate: function (dateStr) {
      if (!dateStr) return '-';
      try {
        var d = new Date(dateStr);
        if (isNaN(d.getTime())) return dateStr;
        return d.toLocaleDateString('es-CO', { year: 'numeric', month: '2-digit', day: '2-digit' });
      } catch (e) {
        return dateStr;
      }
    }
  };

})(window);
