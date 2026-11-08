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
    var groups = select.querySelectorAll("optgroup");
    for (var i = 0; i < groups.length; i++) {
      var group = groups[i];
      var want = group.getAttribute("data-direction");
      var show = !direction || !want || want === direction;
      group.hidden = !show;
      group.disabled = !show;
    }
    var selected = select.options[select.selectedIndex];
    if (selected && selected.parentNode.disabled) select.value = "";
  }

  for (var i = 0; i < radios.length; i++) radios[i].addEventListener("change", apply);
  apply();
})();
