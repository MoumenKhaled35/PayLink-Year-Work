from django.urls import path

from payments.views import PaymentCreateView, PaymentDetailView

urlpatterns = [
    path("payments/", PaymentCreateView.as_view()),
    path("payments/<str:reference>/", PaymentDetailView.as_view()),
]
