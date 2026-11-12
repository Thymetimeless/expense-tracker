// Show only the categories that match the chosen type (expense or income).
// Without JavaScript every category stays visible and the server accepts any of them.
(function () {
  var select = document.querySelector("[data-category-picker]");
  if (!select) return;
  var radios = document.querySelectorAll('input[name="direction"]');

  function current() {
    for (var i = 0; i < radios.length; i++) {
      if (radios[i].checked) return radios[i].value;
    }
    return "";
  }

  function apply() {
    var direction = current();
    var options = select.querySelectorAll("option[data-direction]");
    for (var i = 0; i < options.length; i++) {
      var want = options[i].getAttribute("data-direction");
      var show = !direction || !want || want === direction;
      options[i].hidden = !show;
      options[i].disabled = !show;
    }
    var selected = select.options[select.selectedIndex];
    if (selected && selected.disabled) select.value = "";
  }

  for (var i = 0; i < radios.length; i++) radios[i].addEventListener("change", apply);
  apply();
})();
