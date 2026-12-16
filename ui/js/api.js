/* 页面与插件后端的通信：全部走 /api/plugin/animalese，鉴权用同源 cookie。 */
(function () {
  var BASE = '/api/plugin/animalese';

  function request(path, options) {
    return fetch(BASE + path, options).then(function (res) {
      return res.text().then(function (text) {
        var data = {};
        if (text) {
          try { data = JSON.parse(text); } catch (e) { data = { detail: text }; }
        }
        if (!res.ok) {
          throw new Error(data.detail || ('HTTP ' + res.status));
        }
        return data;
      });
    });
  }

  window.AnimaleseApi = {
    voices: function () {
      return request('/voices');
    },
    preview: function (id) {
      return request('/preview/' + encodeURIComponent(id));
    },
    banks: function () {
      return request('/banks');
    },
    install: function (payload) {
      return request('/banks/install', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    }
  };
})();
