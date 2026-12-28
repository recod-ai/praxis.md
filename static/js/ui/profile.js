// ui/profile.js — the profile dialog (full name, photo)

import { closeOnBackdropClick, escapeAttr } from "../core/dom.js";
import {
  authMode, currentUser, currentUserAvatar, currentUserLabel, displayNameFor, loadUserProfiles,
  metroonProfileUrl, sessionUser, userProfiles,
} from "../core/session.js";
import { avatarHTML } from "./avatars.js";
import { renderCurrentView } from "../views/current.js";

// --- profile dialog: full name + photo, for now just a data: URI kept
// small client-side (photos aren't stored as separate files) ---

const profileDialog = document.getElementById("profile-dialog");
const profileFullName = document.getElementById("profile-full-name");
const profilePhotoInput = document.getElementById("profile-photo-input");
const profilePhotoPreview = document.getElementById("profile-photo-preview");
const profileRemovePhotoBtn = document.getElementById("profile-remove-photo");
const profileEditableFields = document.getElementById("profile-editable-fields");
const profileMetroonNote = document.getElementById("profile-metroon-note");
const profileMetroonLink = document.getElementById("profile-metroon-link");
const profileSaveBtn = document.getElementById("profile-save-btn");
const MAX_PHOTO_BYTES = 2 * 1024 * 1024; // keeps each user's profile .yml small

let pendingPhotoDataUri = null; // full-replace, like the header form: preloaded with the current value, resent as-is unless changed

function renderPhotoPreview() {
  profilePhotoPreview.innerHTML = pendingPhotoDataUri ? `<img src="${escapeAttr(pendingPhotoDataUri)}" alt="" />` : "";
  profileRemovePhotoBtn.hidden = !pendingPhotoDataUri;
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  document.getElementById("edit-profile-btn").addEventListener("click", () => {
    // In oidc mode, name/photo are only editable in metroon (see
    // docs/METROON.md) — swap the editable fields for a link there instead
    // of pretending a local edit would stick (metroon's own push is what
    // actually updates userProfiles, via /api/internal/profile-sync).
    const managedByMetroon = authMode === "oidc" && metroonProfileUrl;
    profileEditableFields.hidden = managedByMetroon;
    profileMetroonNote.hidden = !managedByMetroon;
    profileSaveBtn.hidden = managedByMetroon;
    if (managedByMetroon) {
      profileMetroonLink.href = metroonProfileUrl;
    } else {
      const profile = userProfiles[currentUser()] || {};
      profileFullName.value = profile.full_name || "";
      pendingPhotoDataUri = profile.photo || null;
      profilePhotoInput.value = "";
      renderPhotoPreview();
    }
    profileDialog.showModal();
  });

  profilePhotoInput.addEventListener("change", () => {
    const file = profilePhotoInput.files[0];
    if (!file) return;
    if (file.size > MAX_PHOTO_BYTES) {
      alert("Please choose an image under 2MB.");
      profilePhotoInput.value = "";
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      pendingPhotoDataUri = reader.result;
      renderPhotoPreview();
    };
    reader.readAsDataURL(file);
  });

  profileRemovePhotoBtn.addEventListener("click", () => {
    pendingPhotoDataUri = null;
    profilePhotoInput.value = "";
    renderPhotoPreview();
  });

  document.getElementById("profile-cancel").addEventListener("click", () => profileDialog.close());
  closeOnBackdropClick(profileDialog); // function declaration — hoisted, safe to call ahead of its own definition further down

  document.getElementById("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await fetch("/api/users/me/profile", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ full_name: profileFullName.value.trim() || null, photo: pendingPhotoDataUri }),
    });
    if (res.ok) {
      profileDialog.close();
      await loadUserProfiles();
      currentUserLabel.textContent = displayNameFor(sessionUser);
      currentUserAvatar.innerHTML = avatarHTML(sessionUser);
      renderCurrentView(); // refresh any avatars/names already on screen
    } else {
      alert((await res.json()).detail || "Could not save profile.");
    }
  });
}
