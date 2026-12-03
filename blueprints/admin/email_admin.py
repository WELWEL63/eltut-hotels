"""Admin-only preview and test delivery for transactional email templates."""

from __future__ import annotations

from flask import abort, current_app, flash, redirect, render_template, request, url_for

from blueprints.admin import admin_bp, admin_required
from services import email_test_service


@admin_bp.route("/email-test", methods=["GET", "POST"])
@admin_required
def email_test():
    template_name = (
        request.values.get("template")
        or next(iter(email_test_service.EMAIL_TEMPLATES))
    )
    if template_name not in email_test_service.EMAIL_TEMPLATES:
        abort(404)

    preview_html = None
    try:
        preview_html, _ = email_test_service.render_sample(template_name)
    except email_test_service.EmailTestError as exc:
        current_app.logger.warning("email template preview failed: %s", exc)
        flash(str(exc), "danger")

    if request.method == "POST" and preview_html is not None:
        try:
            recipient, sent = email_test_service.send_sample(template_name)
        except email_test_service.EmailTestError as exc:
            flash(str(exc), "danger")
        else:
            if sent:
                flash(
                    f"Test email accepted by SMTP for {recipient}. "
                    "Check Inbox and Spam for delivery.",
                    "success",
                )
            else:
                flash(
                    "SMTP did not accept the test email. Check the server log for details.",
                    "danger",
                )

    return render_template(
        "admin/email_test.html",
        templates=email_test_service.EMAIL_TEMPLATES,
        selected_template=template_name,
        preview_html=preview_html,
        can_send=bool(
            (current_app.config.get("MAIL_ADMIN_RECIPIENT") or "").strip()
            and email_test_service.email_service.is_configured()
        ),
    )
