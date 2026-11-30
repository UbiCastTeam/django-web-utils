"""
Module to handle file settings.
The OVERRIDE_PATH setting must be set to the local settings override path.
"""
from collections.abc import Iterable
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any

from django.conf import ENVIRONMENT_VARIABLE, settings
from django.utils.functional import empty
from django.utils.translation import gettext as _

from django_web_utils.files_utils import backup_file

logger = logging.getLogger('djwutils.settings_utils')

# Delay in seconds to wait after a uWSGI reload request
UWSGI_RELOAD_DELAY = 0.1


def backup_settings() -> Path | None:
    """
    Make a backup copy of the settings override file.
    See `backup_file` description for more information.
    """
    if getattr(settings, 'OVERRIDE_PATH', None):
        return backup_file(Path(settings.OVERRIDE_PATH))


def _is_valid_setting_name(key: str) -> bool:
    return bool(re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', key))


def _reload_uwsgi() -> bool:
    """
    Ask the uWSGI master process to gracefully reload the workers, so that the
    changes of the settings override file are applied right away.
    The "touch-reload" uWSGI option is not enough on its own: the master checks
    the file modification only periodically, so the request following the
    change (for example the one after a redirection) can be handled by a worker
    which has not been reloaded yet and which still uses the previous settings.
    A short delay is added after the reload request to let the master signal
    the other workers before the response is sent.
    Nothing is done when not running in a uWSGI process with a master process
    (tests, development server, daemons, etc.).
    Returns True if the reload has been requested.
    """
    try:
        import uwsgi
    except ImportError:
        return False
    if not uwsgi.masterpid():
        logger.info('The uWSGI master process is not enabled, the settings changes cannot be reloaded.')
        return False
    logger.info('Requesting a reload of uWSGI to apply the settings changes.')
    if not uwsgi.reload():
        logger.warning('Failed to request a reload of uWSGI to apply the settings changes.')
        return False
    time.sleep(UWSGI_RELOAD_DELAY)
    return True


def _write_file_atomically(path: Path, content: str) -> None:
    """
    Write the content in a temporary file then replace the target file with it,
    so that the target file is never partially written.
    The permissions and the owner of the existing file are kept.
    If the path is a symbolic link, the target of the link is replaced (not the link itself).
    The file is written directly (not atomically) if the temporary file cannot be created
    (directory not writable) or if the owner of the existing file cannot be kept.
    """
    path = path.resolve()
    try:
        initial_stat = path.stat()
    except FileNotFoundError:
        initial_stat = None
    try:
        fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    except PermissionError:
        logger.info('The directory "%s" is not writable, the file "%s" is written directly.', path.parent, path)
        path.write_text(content)
        return
    try:
        with os.fdopen(fd, 'w') as fo:
            fo.write(content)
        if initial_stat is None:
            os.chmod(tmp_path, 0o644)
        else:
            os.chmod(tmp_path, initial_stat.st_mode & 0o7777)
            tmp_stat = os.stat(tmp_path)
            if (tmp_stat.st_uid, tmp_stat.st_gid) != (initial_stat.st_uid, initial_stat.st_gid):
                try:
                    os.chown(tmp_path, initial_stat.st_uid, initial_stat.st_gid)
                except PermissionError:
                    logger.info('The owner of the file "%s" cannot be kept, the file is written directly.', path)
                    Path(tmp_path).unlink()
                    path.write_text(content)
                    return
        os.replace(tmp_path, path)
    except BaseException:
        Path(tmp_path).unlink(missing_ok=True)
        raise


def _get_value_str(value):
    if value is None:
        value_str = 'None'
    elif value is True:
        value_str = 'True'
    elif value is False:
        value_str = 'False'
    elif isinstance(value, (int, float)):
        value_str = str(value)
    elif isinstance(value, list):
        value_str = '['
        for sub_val in value:
            value_str += _get_value_str(sub_val) + ', '
        value_str += ']'
    elif isinstance(value, tuple):
        value_str = '('
        for sub_val in value:
            value_str += _get_value_str(sub_val) + ', '
        value_str += ')'
    elif isinstance(value, dict):
        value_str = '{'
        for key, sub_val in value.items():
            value_str += _get_value_str(key) + ': ' + _get_value_str(sub_val) + ', '
        value_str += '}'
    else:
        # The `repr` function is used to escape all special characters like `\`
        value_str = repr(str(value).replace('\r', ''))
    return value_str


def set_settings(**data: Any) -> tuple[bool, str]:
    # WARNING: this function supports only variables in one line

    if not data:
        return True, _('No changes to save.')

    # Change locally settings
    for key in data.keys():
        if not _is_valid_setting_name(key):
            return False, (_('Invalid setting name: %s') % key)
    for key, value in data.items():
        setattr(settings, key, value)
    logger.info('Updating following settings: %s', list(data.keys()))

    override_path = Path(settings.OVERRIDE_PATH) if getattr(settings, 'OVERRIDE_PATH', None) else None
    if not override_path:
        # Test mode usual use case
        logger.info(
            'Unable to write configuration file, no value is set for "OVERRIDE_PATH" in settings. '
            'Ignore this message if running tests.')
        msg = _('Your changes were not saved but were applied to the running software.')
        return True, msg

    # Get content
    try:
        initial_content = override_path.read_text()
    except FileNotFoundError:
        initial_content = ''
    content = initial_content.strip()
    if content and not content.endswith('\n'):
        content += '\n'

    # Update content
    for key, value in data.items():
        value_str = _get_value_str(value)
        # Do not use `re.sub` here because it breaks escaping of `\`:
        # https://docs.python.org/3/library/re.html#re.sub
        match = re.search(fr'(^|\n)(\s*){key}\s*=.+($|\n)', content)
        if match:
            start, end = match.span()
            grps = match.groups()
            content = f'{content[:start]}{grps[0]}{grps[1]}{key} = {value_str}{grps[2]}{content[end:]}'
        else:
            content += f'{key} = {value_str}\n'

    # Write changes
    if content != initial_content:
        try:
            # Backup settings before writing
            backup_settings()
            # Write settings
            _write_file_atomically(override_path, content)
        except OSError as e:
            logger.warning('Unable to write configuration file. %s', e)
            return False, '%s %s' % (_('Unable to write configuration file:'), e)
        _reload_uwsgi()

    msg = _('Your changes have been applied. The service will be reloaded in a few seconds to make them effective.')
    # The uWSGI reload is requested by `_reload_uwsgi` when running in uWSGI.
    # The "touch-reload" uWSGI parameter (set with the settings override path)
    # is still needed for changes made by other processes (commands, daemons).
    return True, msg


def remove_settings(*keys: str) -> tuple[bool, str]:
    # WARNING: this function supports only variables in one line

    if not keys:
        return True, _('No changes to save.')
    logger.info('Removing following settings: %s', keys)

    # Change locally settings
    for key in keys:
        if not _is_valid_setting_name(key):
            return False, (_('Invalid setting name: %s') % key)
    for key in keys:
        if hasattr(settings, key):
            delattr(settings, key)

    override_path = Path(settings.OVERRIDE_PATH) if getattr(settings, 'OVERRIDE_PATH', None) else None
    if not override_path:
        # Test mode usual use case
        logger.info(
            'Unable to write configuration file, no value is set for "OVERRIDE_PATH" in settings. '
            'Ignore this message if running tests.')
        msg = _('Your changes were not saved but were applied to the running software.')
        return True, msg

    # Get content
    try:
        initial_content = override_path.read_text()
    except FileNotFoundError:
        pass
    else:
        content = initial_content.strip()
        if content and not content.endswith('\n'):
            content += '\n'

        # Update content
        for key in keys:
            content = re.sub(fr'(^|\n)\s*{key}\s*=.+(\n|$)', r'\1', content)

        # Write changes
        if content != initial_content:
            try:
                # Backup settings before writing
                backup_settings()
                # Write settings
                if not content.strip():
                    override_path.unlink(missing_ok=True)
                else:
                    _write_file_atomically(override_path, content)
            except OSError as err:
                logger.warning('Unable to write configuration file. %s', err)
                return False, '%s %s' % (_('Unable to write configuration file:'), err)
            _reload_uwsgi()

    msg = _('Your changes have been applied. The service will be reloaded in a few seconds to make them effective.')
    # The uWSGI reload is requested by `_reload_uwsgi` when running in uWSGI.
    # The "touch-reload" uWSGI parameter (set with the settings override path)
    # is still needed for changes made by other processes (commands, daemons).
    return True, msg


def reload_settings(modules: Iterable[str] = ()) -> None:
    """
    Reload django's settings by forcing the module it depends on
    (DJANGO_SETTINGS_MODULE) to be re-imported. The global django settings
    instance (`from django.conf import settings`) will be refreshed in place
    (i.e. any change in the settings will be visible globally).

    ! NOT THREAD-SAFE !

    :param modules: any other module paths that need to be re-imported.
    """
    for module_path in (*modules, os.environ.get(ENVIRONMENT_VARIABLE)):
        sys.modules.pop(module_path)

    settings._wrapped = empty
