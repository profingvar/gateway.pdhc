from flask import Blueprint

api_bp = Blueprint('api', __name__)

from . import provider      # noqa: E402, F401
from . import observations  # noqa: E402, F401
from . import patient_card  # noqa: E402, F401  (#1049)
from . import patient_tasks  # noqa: E402, F401  (#1072)
from . import clinical_note  # noqa: E402, F401  (T-0012)
