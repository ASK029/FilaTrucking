from django.contrib import messages
from django.db.models import ProtectedError
from django.shortcuts import redirect


class ConfirmDeleteMixin:
    """Shared look and feedback for every DeleteView (QA-055): one confirm page (templates/confirm_delete.html),
    a title/text taken from the view, a Cancel link and a flash message after the delete.

    Set ``delete_label`` ("customer"), optionally ``delete_warning`` and override ``get_cancel_url``.
    """

    template_name = "confirm_delete.html"
    delete_label = "record"
    delete_warning = "This action cannot be undone."

    def get_cancel_url(self):
        raise NotImplementedError

    def get_object_label(self):
        return str(self.object)

    def get_delete_text(self):
        return f"Are you sure you want to permanently delete {self.delete_label} “{self.get_object_label()}”?"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["delete_title"] = f"Delete {self.delete_label}?"
        context["delete_text"] = self.get_delete_text()
        context["delete_warning"] = self.delete_warning
        context["cancel_url"] = self.get_cancel_url()
        return context

    def form_valid(self, form):
        label = f"{self.delete_label[:1].upper()}{self.delete_label[1:]} “{self.get_object_label()}”"
        response = super().form_valid(form)
        messages.success(self.request, f"{label} deleted.")
        return response


class ProtectedDeleteMixin:
    """For DeleteViews of records that other records point to with on_delete=PROTECT (QA-039).

    Instead of cascading (silently erasing IFTA/service/billing history) or crashing with a 500, the delete is refused
    with an explanation and the user is sent back to the record's detail page.
    """

    protected_message = "This record has history attached to it and cannot be deleted."
    protected_redirect = None  # URL name of the detail page, called with pk=<object pk>

    def form_valid(self, form):
        try:
            return super().form_valid(form)
        except ProtectedError as error:
            kinds = sorted({str(obj._meta.verbose_name_plural) for obj in error.protected_objects})
            messages.error(self.request, f"{self.protected_message} It is still used by: {', '.join(kinds)}.")
            return redirect(self.protected_redirect, pk=self.object.pk)
