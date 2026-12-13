# -*- coding: utf-8 -*-
from krita import Krita
from .krita_modern_minimal_ui import KritaModernMinimalExtension

Krita.instance().addExtension(KritaModernMinimalExtension(Krita.instance()))
