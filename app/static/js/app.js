/**
 * Bodyline ERP – Global JavaScript
 */

// ── Auto-dismiss alerts after 4 seconds ────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('.alert-dismissible').forEach(el => {
        setTimeout(() => {
            const bsAlert = bootstrap.Alert.getOrCreateInstance(el);
            bsAlert.close();
        }, 4000);
    });

    // Sidebar active link highlight
    const current = window.location.pathname;
    document.querySelectorAll('.sidebar .nav-link').forEach(link => {
        if (link.getAttribute('href') && current.startsWith(link.getAttribute('href')) && link.getAttribute('href') !== '/') {
            link.classList.add('active');
        }
    });
});

// ── Confirm dialogs for destructive actions ────────────────────────────────
document.addEventListener('click', e => {
    const btn = e.target.closest('[data-confirm]');
    if (btn) {
        if (!confirm(btn.dataset.confirm)) {
            e.preventDefault();
            e.stopPropagation();
        }
    }
});

// ── Barcode input auto-focus helper (for check-in terminal) ───────────────
function keepFocus(inputId) {
    const el = document.getElementById(inputId);
    if (!el) return;
    el.focus();
    document.addEventListener('click', () => setTimeout(() => el.focus(), 100));
}

// ── Number formatting (Swiss: 1'234.56) ───────────────────────────────────
function formatCHF(amount) {
    return new Intl.NumberFormat('de-CH', {
        style: 'currency', currency: 'CHF', minimumFractionDigits: 2
    }).format(amount);
}

// ── Form: prevent double-submit ────────────────────────────────────────────
document.addEventListener('submit', e => {
    const form = e.target;
    // «Abbrechen» in einer Bestätigung (onsubmit="return confirm(…)") oder GET-Formular (Filter, Download)
    if (e.defaultPrevented || (form.method || 'get').toLowerCase() !== 'post') return;
    if (form.dataset.submitted) {
        e.preventDefault();
        return;
    }
    form.dataset.submitted = 'true';
    const btn = form.querySelector('[type=submit]');
    if (btn) {
        if (!btn.dataset.originalHtml) btn.dataset.originalHtml = btn.innerHTML;
        btn.disabled = true;
        btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Wird gespeichert…';
    }
    // Re-enable after 5s as safety net
    setTimeout(() => {
        delete form.dataset.submitted;
        if (btn) { btn.disabled = false; btn.innerHTML = btn.dataset.originalHtml || btn.dataset.originalText || 'Speichern'; }
    }, 5000);
});

// ── Webcam capture (member form) ───────────────────────────────────────────
async function startWebcam(videoId, canvasId, photoInputId, btnId) {
    const video   = document.getElementById(videoId);
    const canvas  = document.getElementById(canvasId);
    const input   = document.getElementById(photoInputId);
    const btn     = document.getElementById(btnId);
    if (!video) return;

    try {
        const stream = await navigator.mediaDevices.getUserMedia({ video: true });
        video.srcObject = stream;
        video.style.display = 'block';
        btn.textContent = 'Foto aufnehmen';
        btn.onclick = () => capturePhoto(video, canvas, input, stream);
    } catch (err) {
        alert('Webcam nicht verfügbar: ' + err.message);
    }
}

function capturePhoto(video, canvas, input, stream) {
    canvas.width  = video.videoWidth  || 320;
    canvas.height = video.videoHeight || 240;
    canvas.getContext('2d').drawImage(video, 0, 0);
    canvas.style.display = 'block';
    input.value = canvas.toDataURL('image/jpeg', 0.85);
    stream.getTracks().forEach(t => t.stop());
    video.style.display = 'none';
}
