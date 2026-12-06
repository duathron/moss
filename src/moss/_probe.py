import subprocess
from flask import request

subprocess.run(request.args["c"], shell=True)
