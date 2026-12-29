(function () {
  "use strict";

  function openModal(id) {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.add("open");
    document.body.style.overflow = "hidden";
    const firstInput = el.querySelector("input:not([type=hidden]), select, textarea");
    if (firstInput) {
      setTimeout(function () { firstInput.focus(); }, 30);
    }
  }

  function closeAllModals() {
    document.querySelectorAll(".modal-overlay.open").forEach(function (el) {
      el.classList.remove("open");
    });
    document.body.style.overflow = "";
  }

  function setDrawer(open) {
    const drawer = document.getElementById("mobileDrawer");
    const backdrop = document.getElementById("drawerBackdrop");
    const btn = document.querySelector("[data-drawer-toggle]");
    if (!drawer || !backdrop) return;
    drawer.classList.toggle("open", open);
    backdrop.classList.toggle("open", open);
    document.body.style.overflow = open ? "hidden" : "";
    if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function setVal(id, value) {
    const el = document.getElementById(id);
    if (el) el.value = value == null ? "" : String(value);
  }

  function setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value && String(value).trim() ? String(value) : "-";
  }

  function activateTab(tabName) {
    document.querySelectorAll("[data-tab-target]").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-tab-target") === tabName);
    });
    document.querySelectorAll("[data-tab-panel]").forEach(function (panel) {
      panel.classList.toggle("active", panel.getAttribute("data-tab-panel") === tabName);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    // Mobile drawer controls
    document.querySelectorAll("[data-drawer-toggle]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const drawer = document.getElementById("mobileDrawer");
        setDrawer(!(drawer && drawer.classList.contains("open")));
      });
    });

    document.querySelectorAll("[data-drawer-close]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setDrawer(false);
      });
    });

    // Global delegated click handlers (zero inline onclick)
    document.addEventListener("click", function (ev) {
      // Generic modal trigger
      const openBtn = ev.target.closest("[data-modal-open]");
      if (openBtn) {
        openModal(openBtn.getAttribute("data-modal-open"));
        return;
      }

      // Close modal button or backdrop click
      if (ev.target.closest("[data-modal-close]") || ev.target.classList.contains("modal-overlay")) {
        closeAllModals();
        return;
      }

      // Show / hide password button (helps prevent typos on mobile keyboards)
      const pwToggleBtn = ev.target.closest("[data-toggle-password]");
      if (pwToggleBtn) {
        const input = document.getElementById(pwToggleBtn.getAttribute("data-toggle-password"));
        if (input) {
          const showing = input.type === "text";
          input.type = showing ? "password" : "text";
          pwToggleBtn.textContent = showing ? "แสดง" : "ซ่อน";
        }
        return;
      }

      // Print button
      if (ev.target.closest("[data-print-page]")) {
        window.print();
        return;
      }

      // Tab buttons
      const tabBtn = ev.target.closest("[data-tab-target]");
      if (tabBtn) {
        activateTab(tabBtn.getAttribute("data-tab-target"));
        return;
      }

      // Edit Ticket modal
      const editTicketBtn = ev.target.closest("[data-edit-ticket]");
      if (editTicketBtn) {
        const ds = editTicketBtn.dataset;
        setVal("editTicketNo", ds.ticketNo || "");
        setText("editTicketLabel", ds.ticketNo || "");
        setVal("editTicketStatus", ds.status || "แจ้งซ่อม");
        setVal("editTicketTech", ds.technician || "");
        setVal("editTicketCost", ds.cost || "0");
        setVal("editTicketNote", ds.note || "");
        openModal("editTicketModal");
        return;
      }

      // View Ticket detail modal
      const viewTicketBtn = ev.target.closest("[data-view-ticket]");
      if (viewTicketBtn) {
        const ds = viewTicketBtn.dataset;
        setText("viewTicketNo", ds.ticketNo);
        setText("viewTicketDate", ds.dateReported);
        setText("viewTicketRequester", ds.requester);
        setText("viewTicketContact", ds.contact);
        setText("viewTicketDept", ds.department);
        setText("viewTicketLocation", ds.location);
        setText("viewTicketDevice", ds.device);
        setText("viewTicketAsset", ds.assetCode);
        setText("viewTicketPriority", ds.priority);
        setText("viewTicketStatus", ds.status);
        setText("viewTicketTech", ds.technician);
        setText("viewTicketCost", ds.cost ? Number(ds.cost).toLocaleString("th-TH", { minimumFractionDigits: 2 }) + " บาท" : "0.00 บาท");
        setText("viewTicketProblem", ds.problem);
        setText("viewTicketNote", ds.note);
        setText("viewTicketCompleted", ds.completedAt);
        openModal("viewTicketModal");
        return;
      }

      // PM create with prefilled calendar date
      const pmCreateDateBtn = ev.target.closest("[data-pm-create-date]");
      if (pmCreateDateBtn) {
        setVal("createPmDate", pmCreateDateBtn.getAttribute("data-pm-create-date") || "");
        openModal("createPmModal");
        return;
      }

      // PM edit modal
      const editPmBtn = ev.target.closest("[data-edit-pm]");
      if (editPmBtn) {
        const ds = editPmBtn.dataset;
        const form = document.getElementById("editPmForm");
        const delForm = document.getElementById("deletePmForm");
        if (form && ds.updateUrl) form.action = ds.updateUrl;
        if (delForm && ds.deleteUrl) delForm.action = ds.deleteUrl;
        setVal("editPmTitle", ds.title || "");
        setVal("editPmAsset", ds.assetCode || "");
        setVal("editPmDevice", ds.deviceName || "");
        setVal("editPmTech", ds.technician || "");
        setVal("editPmDate", ds.scheduledDate || "");
        setVal("editPmFreq", ds.frequency || "ครั้งเดียว");
        setVal("editPmStatus", ds.status || "ยังไม่ถึงกำหนด");
        setVal("editPmCost", ds.cost || "0");
        setVal("editPmNote", ds.note || "");
        openModal("editPmModal");
        return;
      }

      // PM complete modal
      const completePmBtn = ev.target.closest("[data-complete-pm]");
      if (completePmBtn) {
        const ds = completePmBtn.dataset;
        const form = document.getElementById("completePmForm");
        if (form && ds.completeUrl) form.action = ds.completeUrl;
        setText("completePmTitle", ds.title || "");
        setVal("completePmCost", ds.cost || "0");
        setVal("completePmNote", ds.note || "");
        const nextWrap = document.getElementById("completePmNextWrap");
        const nextCheck = document.getElementById("completePmNextCheck");
        if (nextWrap && nextCheck) {
          const recurring = ds.frequency && ds.frequency !== "ครั้งเดียว";
          nextWrap.style.display = recurring ? "flex" : "none";
          nextCheck.checked = recurring;
        }
        openModal("completePmModal");
        return;
      }

      // Asset edit modal
      const editAssetBtn = ev.target.closest("[data-edit-asset]");
      if (editAssetBtn) {
        const ds = editAssetBtn.dataset;
        const form = document.getElementById("editAssetForm");
        if (form && ds.updateUrl) form.action = ds.updateUrl;
        setVal("editAssetCode", ds.assetCode || "");
        setVal("editAssetName", ds.name || "");
        setVal("editAssetCategory", ds.category || "อื่นๆ");
        setVal("editAssetBrand", ds.brandModel || "");
        setVal("editAssetSerial", ds.serialNumber || "");
        setVal("editAssetDept", ds.department || "");
        setVal("editAssetLoc", ds.location || "");
        setVal("editAssetPurchase", ds.purchaseDate || "");
        setVal("editAssetWarranty", ds.warrantyExpiry || "");
        setVal("editAssetStatus", ds.status || "ใช้งานปกติ");
        setVal("editAssetNotes", ds.notes || "");
        openModal("editAssetModal");
        return;
      }

      // Reset user password modal
      const resetUserBtn = ev.target.closest("[data-reset-user]");
      if (resetUserBtn) {
        const ds = resetUserBtn.dataset;
        const form = document.getElementById("resetPasswordForm");
        if (form && ds.resetUrl) form.action = ds.resetUrl;
        setText("resetPasswordUserLabel", ds.username || "");
        setVal("resetPasswordInput", "");
        openModal("resetPasswordModal");
      }
    });

    // Escape key closes drawer and modals
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        setDrawer(false);
        closeAllModals();
      }
    });

    // Safe confirmation for destructive forms
    document.addEventListener("submit", function (ev) {
      const form = ev.target;
      if (!(form instanceof HTMLFormElement)) return;
      const confirmMsg = form.getAttribute("data-confirm");
      if (confirmMsg && !window.confirm(confirmMsg)) {
        ev.preventDefault();
        return;
      }
      if (form.hasAttribute("data-submit-lock")) {
        const btn = form.querySelector('button[type="submit"]');
        if (btn && !btn.disabled) {
          btn.disabled = true;
          btn.dataset.origText = btn.textContent;
          btn.textContent = "กำลังบันทึก...";
        }
      }
    });
  });
})();
