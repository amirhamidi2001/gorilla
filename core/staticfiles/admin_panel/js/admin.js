(function () {
  "use strict";

  function qs(sel, ctx) { return (ctx || document).querySelector(sel); }
  function qsa(sel, ctx) { return Array.from((ctx || document).querySelectorAll(sel)); }

  document.addEventListener("DOMContentLoaded", function () {
    initSidebarToggle();
    initUserMenu();
    initModals();
    initToasts();
    initBulkSelect();
  });

  function initSidebarToggle() {
    var toggle = qs("[data-ap-sidebar-toggle]");
    var sidebar = qs(".ap-sidebar");
    if (!toggle || !sidebar) return;
    toggle.addEventListener("click", function () {
      sidebar.classList.toggle("open");
    });
    document.addEventListener("click", function (e) {
      if (window.innerWidth > 860) return;
      if (!sidebar.contains(e.target) && !toggle.contains(e.target)) {
        sidebar.classList.remove("open");
      }
    });
  }

  function initUserMenu() {
    qsa("[data-ap-dropdown-toggle]").forEach(function (btn) {
      var dropdown = qs(btn.getAttribute("data-ap-dropdown-toggle"));
      if (!dropdown) return;
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        dropdown.classList.toggle("open");
      });
    });
    document.addEventListener("click", function () {
      qsa(".ap-dropdown.open").forEach(function (d) { d.classList.remove("open"); });
    });
  }

  function initModals() {
    qsa("[data-ap-confirm]").forEach(function (trigger) {
      trigger.addEventListener("click", function (e) {
        e.preventDefault();
        var message = trigger.getAttribute("data-ap-confirm") || "این عملیات قابل بازگشت نیست. ادامه می‌دهید؟";
        var formSelector = trigger.getAttribute("data-ap-confirm-form");
        var targetForm = formSelector ? qs(formSelector) : trigger.closest("form");
        showConfirmModal(message, function () {
          if (targetForm) targetForm.submit();
          else if (trigger.tagName === "A") window.location.href = trigger.href;
        });
      });
    });
  }

  function showConfirmModal(message, onConfirm) {
    var backdrop = qs("#ap-confirm-modal");
    if (!backdrop) return;
    qs("#ap-confirm-message", backdrop).textContent = message;
    backdrop.classList.add("open");

    var confirmBtn = qs("#ap-confirm-btn", backdrop);
    var cancelBtn = qs("#ap-confirm-cancel", backdrop);

    function cleanup() {
      backdrop.classList.remove("open");
      confirmBtn.removeEventListener("click", onConfirmClick);
      cancelBtn.removeEventListener("click", cleanup);
    }
    function onConfirmClick() {
      cleanup();
      onConfirm();
    }
    confirmBtn.addEventListener("click", onConfirmClick);
    cancelBtn.addEventListener("click", cleanup);
  }

  function initToasts() {
    var container = qs("#ap-toast-container");
    if (!container) return;
    qsa(".ap-server-message").forEach(function (el) {
      var type = el.getAttribute("data-type") || "info";
      var text = el.textContent;
      var toast = document.createElement("div");
      toast.className = "ap-toast " + type;
      toast.textContent = text;
      container.appendChild(toast);
      setTimeout(function () {
        toast.style.opacity = "0";
        toast.style.transition = "opacity .3s";
        setTimeout(function () { toast.remove(); }, 300);
      }, 4000);
    });
  }

  function initBulkSelect() {
    var selectAll = qs("[data-ap-select-all]");
    if (!selectAll) return;
    var boxes = qsa('input[name="selected"]');
    selectAll.addEventListener("change", function () {
      boxes.forEach(function (b) { b.checked = selectAll.checked; });
    });
  }

  window.apShowLoading = function (btn) {
    if (!btn) return;
    btn.disabled = true;
    btn.dataset.originalText = btn.innerHTML;
    btn.innerHTML = '<span class="ap-spinner" style="width:14px;height:14px;border-width:2px;"></span>';
  };
})();
