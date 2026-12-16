/* 页面入口：绑定按钮，拉第一版数据。 */
(function () {
  document.getElementById('refresh').addEventListener('click', function () {
    window.AnimaleseGallery.reset();
    window.AnimaleseGallery.load();
    window.AnimaleseBanks.load();
  });

  window.AnimaleseBanks.bind();
  window.AnimaleseGallery.load();
  window.AnimaleseBanks.load();
})();
