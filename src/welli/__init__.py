import os

# Before numpy is loaded: our matrices are small, and waiting for BLAS threads on a busy computer costs more than the
# 2 ms a block may take.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
