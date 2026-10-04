import json
from datetime import timedelta

from django.contrib.auth import authenticate, login as django_login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import FailedLoginAttempt, SecurityUser


def _get_client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "0.0.0.0")


def _request_user_role(request):
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return None
    try:
        return SecurityUser.objects.get(user=request.user).role
    except SecurityUser.DoesNotExist:
        return None


def _admin_required_response(request):
    if _request_user_role(request) != "Admin":
        return JsonResponse({
            "status": "error",
            "message": "Only administrators can perform this action",
        }, status=403)
    return None


def _is_email_blocked(email):
    if not email:
        return False
    return FailedLoginAttempt.objects.filter(
        email__iexact=email,
        blocked=True,
    ).exists()


def _sync_security_user_block(email, blocked):
    try:
        security_user = SecurityUser.objects.get(user__email__iexact=email)
    except SecurityUser.DoesNotExist:
        return
    if blocked:
        security_user.status = "Locked"
        security_user.is_locked = True
        security_user.save()


def _record_failed_login(email, ip_address):
    if not email:
        return
    failed_login = (
        FailedLoginAttempt.objects.filter(email=email)
        .order_by("-last_attempt")
        .first()
    )
    if failed_login:
        failed_login.attempts += 1
        failed_login.ip_address = ip_address
        failed_login.save()
        return
    FailedLoginAttempt.objects.create(
        email=email,
        ip_address=ip_address,
        attempts=1,
        blocked=False,
    )


@csrf_exempt
@require_http_methods(["GET"])
def get_security_stats(request):
    try:
        one_hour_ago = timezone.now() - timedelta(hours=1)
        one_day_ago = timezone.now() - timedelta(hours=24)
        return JsonResponse({
            "status": "success",
            "stats": {
                "activeSessions": SecurityUser.objects.filter(status="Active").count(),
                "failedLogins1h": FailedLoginAttempt.objects.filter(last_attempt__gte=one_hour_ago).count(),
                "wafBlocked": FailedLoginAttempt.objects.filter(blocked=True, last_attempt__gte=one_day_ago).count(),
                "dlpAlerts": 0,
            },
        })
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def login_api(request):
    try:
        body = json.loads(request.body)
        email = body.get("email")
        password = body.get("password")

        if not email or not password:
            return JsonResponse({
                "status": "error",
                "message": "Email and password required",
            }, status=400)

        if _is_email_blocked(email):
            return JsonResponse({
                "status": "error",
                "message": "Access blocked due to failed login activity",
            }, status=403)

        try:
            security_user = SecurityUser.objects.get(user__email=email)
        except SecurityUser.DoesNotExist:
            _record_failed_login(email, _get_client_ip(request))
            return JsonResponse({
                "status": "error",
                "message": "User not found",
            }, status=404)

        client_ip = _get_client_ip(request)

        if security_user.is_locked:
            _record_failed_login(email, client_ip)
            return JsonResponse({
                "status": "error",
                "message": "Account locked",
            }, status=403)

        user = authenticate(
            username=security_user.user.username,
            password=password,
        )
        if user is None:
            _record_failed_login(email, client_ip)
            return JsonResponse({
                "status": "error",
                "message": "Invalid credentials",
            }, status=401)

        django_login(request, user)
        security_user.ip_address = client_ip
        security_user.save()
        security_user.refresh_from_db()
        user.refresh_from_db()

        return JsonResponse({
            "status": "success",
            "user": security_user.to_dict(),
        })
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
@require_http_methods(["GET"])
def get_security_users(request):
    try:
        data = [user.to_dict() for user in SecurityUser.objects.all().order_by("id")]
        return JsonResponse({"status": "success", "users": data})
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def create_security_user(request):
    try:
        denied = _admin_required_response(request)
        if denied:
            return denied

        body = json.loads(request.body)
        email = body.get("email")
        password = body.get("password")
        role = body.get("role")
        name = body.get("name")

        if not email or not password or not role:
            return JsonResponse({
                "status": "error",
                "message": "Missing required fields",
            }, status=400)

        if User.objects.filter(username=email).exists():
            return JsonResponse({
                "status": "error",
                "message": "User already exists",
            }, status=400)

        django_user = User.objects.create_user(
            username=email,
            email=email,
            password=password,
            first_name=name or "",
        )
        security_user = SecurityUser.objects.create(
            user=django_user,
            role=role,
            status="Active",
            ip_address=_get_client_ip(request),
            is_locked=False,
        )
        return JsonResponse({
            "status": "success",
            "message": "User created",
            "user": security_user.to_dict(),
        })
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
@require_http_methods(["PATCH"])
def update_security_user(request, user_id):
    try:
        denied = _admin_required_response(request)
        if denied:
            return denied

        security_user = SecurityUser.objects.get(id=user_id)
        body = json.loads(request.body)
        email = body.get("email")
        role = body.get("role")
        name = body.get("name")

        if email:
            security_user.user.email = email
            security_user.user.username = email
        if name:
            security_user.user.first_name = name
        security_user.user.save()
        if role:
            security_user.role = role
        security_user.save()

        return JsonResponse({
            "status": "success",
            "message": "User updated",
            "user": security_user.to_dict(),
        })
    except SecurityUser.DoesNotExist:
        return JsonResponse({"status": "error", "message": "User not found"}, status=404)
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
@require_http_methods(["DELETE"])
def delete_security_user(request, user_id):
    try:
        denied = _admin_required_response(request)
        if denied:
            return denied
        security_user = SecurityUser.objects.get(id=user_id)
        security_user.user.delete()
        return JsonResponse({"status": "success", "message": "User deleted"})
    except SecurityUser.DoesNotExist:
        return JsonResponse({"status": "error", "message": "User not found"}, status=404)
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
def toggle_user_lock(request, user_id):
    if request.method != "PATCH":
        return JsonResponse({"error": "PATCH required"}, status=405)

    denied = _admin_required_response(request)
    if denied:
        return denied

    try:
        security_user = SecurityUser.objects.get(id=user_id)
        if security_user.status == "Active":
            security_user.status = "Locked"
            security_user.is_locked = True
        else:
            security_user.status = "Active"
            security_user.is_locked = False
        security_user.save()
        return JsonResponse({"id": security_user.id, "newStatus": security_user.status})
    except SecurityUser.DoesNotExist:
        return JsonResponse({"error": "User not found"}, status=404)


@csrf_exempt
@require_http_methods(["GET"])
def get_failed_logins(request):
    try:
        data = [item.to_dict() for item in FailedLoginAttempt.objects.all().order_by("-last_attempt")]
        return JsonResponse({"status": "success", "failedLogins": data})
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
def create_failed_login(request):
    try:
        body = json.loads(request.body)
        failed_login = FailedLoginAttempt.objects.create(
            email=body.get("email"),
            ip_address=body.get("ip"),
            attempts=body.get("attempts", 1),
            blocked=body.get("blocked", False),
        )
        return JsonResponse({
            "status": "success",
            "message": "Failed login created",
            "data": failed_login.to_dict(),
        })
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
@require_http_methods(["PATCH"])
def toggle_failed_login_block(request, login_id):
    try:
        denied = _admin_required_response(request)
        if denied:
            return denied
        failed_login = FailedLoginAttempt.objects.get(id=login_id)
        failed_login.blocked = not failed_login.blocked
        failed_login.save()
        _sync_security_user_block(failed_login.email, failed_login.blocked)
        return JsonResponse({"status": "success", "data": failed_login.to_dict()})
    except FailedLoginAttempt.DoesNotExist:
        return JsonResponse({"status": "error", "message": "Record not found"}, status=404)
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
@require_http_methods(["DELETE"])
def delete_failed_login(request, login_id):
    try:
        failed_login = FailedLoginAttempt.objects.get(id=login_id)
        failed_login.delete()
        return JsonResponse({"status": "success", "message": "Failed login deleted"})
    except FailedLoginAttempt.DoesNotExist:
        return JsonResponse({"status": "error", "message": "Record not found"}, status=404)
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


@csrf_exempt
@require_http_methods(["POST"])
@login_required
def logout_api(request):
    logout(request)
    return JsonResponse({"success": True})
