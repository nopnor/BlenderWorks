"""Custom task-specific operator registry for verifier."""
from .a01b import OPS as A01B_OPS
from .r24a import OPS as R24A_OPS

CUSTOM_OPERATORS = {}
CUSTOM_OPERATORS.update(A01B_OPS)
CUSTOM_OPERATORS.update(R24A_OPS)
