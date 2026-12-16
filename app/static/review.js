const byId = (id) => document.getElementById(id);
const queueView = byId("queue-view");
const detailView = byId("detail-view");
const reviewForm = byId("review-form");
const notice = byId("notice");
const statusLabels = {
    uploaded: "Uploaded",
    processing: "Reading PDF",
    needs_review: "Needs review",
    failed: "Extraction failed",
    approved: "Approved",
};
const fieldLabels = {
    vendor_name: "Vendor",
    invoice_number: "Invoice number",
    invoice_date: "Invoice date",
    currency: "Currency",
    subtotal: "Subtotal",
    tax_amount: "Tax",
    total_amount: "Total",
};
const errorMessages = {
    ocr_timeout: "The scan took too long to read. Try extracting it again.",
    ocr_unavailable: "Windows OCR could not read this scan. Check your installed recognizer and try again.",
    document_read_failed: "The stored PDF could not be read. Open the original to check the file.",
    interrupted: "This attempt was interrupted. Try extracting it again.",
};

async function api(path, options = {}) {
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok) {
        const detail = result.detail;
        const message = typeof detail === "string"
            ? detail
            : detail?.map((issue) => fieldLabels[issue.loc.at(-1)] + " — " + issue.msg).join(" ");
        throw new Error(message || "This action could not be completed.");
    }
    return result;
}

function showNotice(message, error = false) {
    notice.textContent = message;
    notice.classList.toggle("error", error);
    notice.hidden = false;
}

function clearNotice() {
    notice.hidden = true;
    notice.textContent = "";
}

function setStatus(element, status) {
    element.textContent = statusLabels[status] || status;
    element.className = "pill " + status;
}

function formatDate(value) {
    const parsed = new Date(value.endsWith("Z") ? value : value + "Z");
    return Number.isNaN(parsed.valueOf()) ? value : new Intl.DateTimeFormat(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
    }).format(parsed);
}

function compactMoney(value) {
    return String(value).replace(/(\.\d*?)0+$/, "$1").replace(/\.$/, "");
}

function amountText(invoice) {
    if (invoice.total_amount === null) return "—";
    return [invoice.currency, compactMoney(invoice.total_amount)].filter(Boolean).join(" ");
}

function cell(text) {
    const element = document.createElement("td");
    if (text !== undefined) element.textContent = text;
    return element;
}

function addInvoiceRow(invoice) {
    const row = document.createElement("tr");
    const documentCell = cell();
    const link = document.createElement("a");
    link.href = "/review/" + invoice.id;
    link.textContent = invoice.original_filename;
    documentCell.append(link);
    const statusCell = cell();
    const pill = document.createElement("span");
    setStatus(pill, invoice.status);
    statusCell.append(pill);
    row.append(documentCell, cell(invoice.invoice_number ?? "—"), statusCell, cell(amountText(invoice)));
    byId("queue-table").tBodies[0].append(row);
}

async function loadQueue(before) {
    clearNotice();
    const loadMore = byId("load-more");
    loadMore.disabled = true;
    try {
        const suffix = before === undefined ? "" : "?before=" + before;
        const invoices = await api("/invoices" + suffix);
        byId("queue-empty").hidden = Boolean(before || invoices.length);
        if (invoices.length) byId("queue-table").hidden = false;
        invoices.forEach(addInvoiceRow);
        loadMore.hidden = invoices.length < 30;
        if (!loadMore.hidden) loadMore.dataset.before = invoices.at(-1).id;
    } catch (error) {
        showNotice(error.message, true);
    } finally {
        loadMore.disabled = false;
    }
}

function displayAttempt(attempt) {
    const disclosure = document.createElement("details");
    const summary = document.createElement("summary");
    const label = { succeeded: "Proposal", failed: "Failed", processing: "Reading PDF" };
    summary.textContent = label[attempt.status] + " · " + attempt.model_name + " · " + formatDate(attempt.started_at);
    disclosure.append(summary);
    if (attempt.error_code) {
        const error = document.createElement("p");
        error.textContent = errorMessages[attempt.error_code] || attempt.error_code;
        disclosure.append(error);
    }
    const proposal = attempt.raw_result;
    if (proposal?.fields) {
        const fields = document.createElement("dl");
        for (const [name, label] of Object.entries(fieldLabels)) {
            const term = document.createElement("dt");
            const value = document.createElement("dd");
            term.textContent = label;
            value.textContent = proposal.fields[name] ?? "—";
            fields.append(term, value);
        }
        disclosure.append(fields);
    }
    if (proposal?.text) {
        const text = document.createElement("pre");
        text.textContent = proposal.text;
        disclosure.append(text);
    }
    return disclosure;
}

function showInvoice(invoice) {
    const extractButton = byId("extract-button");
    const hint = byId("review-hint");
    const latest = invoice.attempts[0];
    const editable = invoice.status === "needs_review";
    const approved = invoice.status === "approved";
    const processing = invoice.status === "processing";
    byId("document-name").textContent = invoice.original_filename;
    document.title = invoice.original_filename + " | Invoice AI Review";
    byId("document-caption").textContent = approved
        ? "Approved " + formatDate(invoice.approved_at)
        : "Uploaded " + formatDate(invoice.created_at);
    setStatus(byId("invoice-status"), invoice.status);
    byId("review-workspace").hidden = false;
    const source = "/invoices/" + invoice.id;
    byId("original-link").href = source + "/document";
    const preview = byId("pdf-preview");
    if (!preview.getAttribute("src")) preview.src = source + "/preview";

    reviewForm.hidden = !(editable || approved);
    reviewForm.querySelector(".actions").hidden = approved;
    const retryTime = processing && latest ? new Date(latest.started_at + "Z").valueOf() + 120000 : null;
    const canRetry = processing && retryTime && retryTime <= Date.now();
    extractButton.hidden = !(invoice.status === "uploaded" || invoice.status === "failed" || canRetry);
    extractButton.textContent = invoice.status === "uploaded" ? "Extract fields" : "Retry extraction";
    const messages = {
        uploaded: "Extract the fields to start reviewing this invoice.",
        processing: canRetry ? "The previous extraction stopped responding. Try extracting again." : "Reading the document. This page will update automatically.",
        needs_review: latest?.raw_result?.review_reason
            ? "No readable text was found. Enter the fields using the original PDF."
            : "Compare the fields with the PDF before approving.",
        failed: errorMessages[latest?.error_code] || "Extraction failed. Try extracting the document again.",
        approved: "The reviewed values have been saved.",
    };
    hint.textContent = messages[invoice.status] || "";

    for (const [name] of Object.entries(fieldLabels)) {
        const input = reviewForm.elements.namedItem(name);
        const value = invoice[name];
        input.value = name.endsWith("amount") || name === "subtotal"
            ? (value === null ? "" : compactMoney(value))
            : (value ?? "");
        if (input.type === "date") input.disabled = approved;
        else input.readOnly = approved;
    }
    const attempts = byId("attempts");
    attempts.replaceChildren(...invoice.attempts.map(displayAttempt));
    byId("history").hidden = invoice.attempts.length === 0;
    if (processing && !canRetry) window.setTimeout(loadInvoice, 2000);
}

async function loadInvoice() {
    try {
        showInvoice(await api("/invoices/" + invoiceId));
    } catch (error) {
        showNotice(error.message, true);
    }
}

const invoiceId = location.pathname.match(/^\/review\/(\d+)\/?$/)?.[1];
if (invoiceId) {
    detailView.hidden = false;
    loadInvoice();
} else {
    queueView.hidden = false;
    loadQueue();
}

byId("load-more").addEventListener("click", (event) => loadQueue(event.currentTarget.dataset.before));

byId("upload-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    clearNotice();
    const form = event.currentTarget;
    const button = form.querySelector("button");
    button.disabled = true;
    try {
        const invoice = await api("/invoices", { method: "POST", body: new FormData(form) });
        location.assign("/review/" + invoice.id);
    } catch (error) {
        showNotice(error.message, true);
    } finally {
        button.disabled = false;
    }
});

byId("pdf-preview").addEventListener("error", (event) => {
    event.currentTarget.hidden = true;
    byId("preview-error").hidden = false;
});

byId("extract-button").addEventListener("click", async (event) => {
    clearNotice();
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = "Reading PDF…";
    try {
        showInvoice(await api("/invoices/" + invoiceId + "/extract", { method: "POST" }));
    } catch (error) {
        showNotice(error.message, true);
        await loadInvoice();
    } finally {
        button.disabled = false;
    }
});

reviewForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearNotice();
    const approving = event.submitter?.value === "approve";
    const fields = {};
    for (const [name, label] of Object.entries(fieldLabels)) {
        const input = reviewForm.elements.namedItem(name);
        const value = input.value.trim();
        if (approving && input.hasAttribute("data-required") && !value) {
            showNotice(label + " is required before approving.", true);
            input.focus();
            return;
        }
        fields[name] = name === "currency" ? value.toUpperCase() || null : value || null;
    }
    const buttons = [...reviewForm.querySelectorAll("button")];
    buttons.forEach((button) => { button.disabled = true; });
    const endpoint = "/invoices/" + invoiceId + (approving ? "/approve" : "");
    try {
        showInvoice(await api(endpoint, {
            method: approving ? "POST" : "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(fields),
        }));
        showNotice(approving ? "Invoice approved." : "Changes saved.");
    } catch (error) {
        showNotice(error.message, true);
    } finally {
        buttons.forEach((button) => { button.disabled = false; });
    }
});

