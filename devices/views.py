import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from devices.models import Account, Device

from django.contrib.auth import login



