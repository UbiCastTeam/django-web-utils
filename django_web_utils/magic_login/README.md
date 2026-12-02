# Magic login for Django

This feature allows a list of predefined users to log in using their email address.
It is based on the Django mecanism to reset account passwords.


## Workflow

- A user goes to the magic login page.
- The user enters his email address.
- An email is sent to the user with a link to log in.
- The user clicks on the link.
- The user is logged in in the site.

Note: The link can be used only once and its validity duration can be configured with the Django setting `PASSWORD_RESET_TIMEOUT`.


## Setup

In your project `AUTHENTICATION_BACKENDS` setting, add `django_web_utils.magic_login.backend.MagicLoginBackend`.

Create a sub class of the view `django_web_utils.magic_login.views.MagicLoginView` and:
- Configure the class attributes:
    - `users_json_path: Path`
    - `template_view: str`
    - `template_email: Optional[str]`
    - `request_cooldown: int` (minimum delay in seconds between two link requests for the same email address, default: 60)
- Implement the functions (classmethod):
    - `get_users(cls) -> dict[str, AbstractBaseUser]`
    - `create_user(cls, info: dict) -> AbstractBaseUser`

More details are available in the [source file](./views.py).

Add the view sub class in your `urls.py`, for example:

```python
from django.urls import path

from myproject.views import MyMagicLoginView

urlpatterns = [
    # ...
    path('login-magic/', MyMagicLoginView.as_view(), name='login-magic'),
]
```


## Usage in an API

The method `send_link` of the view sends the login link without using the Django messages framework, so it can be used in an API view.
The path of the magic login view must be given because the link targets the request path by default.

```python
from django.http import JsonResponse
from django.urls import reverse
from django_web_utils.magic_login.views import MagicLinkStatus

from myproject.views import MyMagicLoginView


def api_magic_login(request):
    # Check the email and the next URL first (see `RequestMagicLoginForm` and `MagicLoginView.is_safe_url`)
    status, msg = MyMagicLoginView().send_link(request, email, next_url, link_path=reverse('login-magic'))
    if status == MagicLinkStatus.COOLDOWN:
        return JsonResponse({'error': msg}, status=429)
    if status == MagicLinkStatus.ERROR:
        return JsonResponse({'error': msg}, status=500)
    return JsonResponse({'message': msg})
```

The link can be used only in the browser session which requested it.


## Cleaning

To delete useless user accounts that are no more registered in the json file, call the following method:

```python
from myproject.views import MyMagicLoginView

MyMagicLoginView.delete_unregistered_users()
```

Make sure you have correctly defined the method `get_users` in your custom class otherwise the cleaning method will do nothing.
This method should return something like:

```
{
    'magic-user1@exmaple.com': <User object 1>,
    'magic-user2@exmaple.com': <User object 2>,
    ...
}
```
