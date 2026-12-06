"""macOS Keychain storage; JSON contains metadata and references only."""
import ctypes as C
import json
import os
import tempfile
from pathlib import Path
S=C.CDLL('/System/Library/Frameworks/Security.framework/Security')
F=C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
F.CFRelease.argtypes=[C.c_void_p]
S.SecKeychainAddGenericPassword.argtypes=[C.c_void_p,C.c_uint32,C.c_char_p,C.c_uint32,C.c_char_p,C.c_uint32,C.c_void_p,C.POINTER(C.c_void_p)]
S.SecKeychainFindGenericPassword.argtypes=[C.c_void_p,C.c_uint32,C.c_char_p,C.c_uint32,C.c_char_p,C.POINTER(C.c_uint32),C.POINTER(C.c_void_p),C.POINTER(C.c_void_p)]
S.SecKeychainItemModifyAttributesAndData.argtypes=[C.c_void_p,C.c_void_p,C.c_uint32,C.c_void_p]
S.SecKeychainItemFreeContent.argtypes=[C.c_void_p,C.c_void_p]
def get_secret(service,account):
    svc=service.encode();who=str(account).encode();n=C.c_uint32();data=C.c_void_p();item=C.c_void_p()
    status=S.SecKeychainFindGenericPassword(None,len(svc),svc,len(who),who,C.byref(n),C.byref(data),C.byref(item))
    try:
        if status: raise RuntimeError('키체인 항목을 읽을 수 없습니다')
        return C.string_at(data,n.value).decode()
    finally:
        if data.value:S.SecKeychainItemFreeContent(None,data)
        if item.value:F.CFRelease(item)
def put_secret(service,account,value):
    svc=service.encode();who=str(account).encode();raw=value.encode();item=C.c_void_p()
    status=S.SecKeychainAddGenericPassword(None,len(svc),svc,len(who),who,len(raw),raw,None)
    if status==-25299:
        status=S.SecKeychainFindGenericPassword(None,len(svc),svc,len(who),who,None,None,C.byref(item))
        try:
            if not status:status=S.SecKeychainItemModifyAttributesAndData(item,None,len(raw),raw)
        finally:
            if item.value:F.CFRelease(item)
    if status:raise RuntimeError('키체인 항목을 저장할 수 없습니다')
def load_config(path):
    path=Path(path)
    cfg=json.loads(path.read_text()) if path.exists() else {}
    for key in ('app_secret','access_token'):
        ref=cfg.get(key+'_keychain')
        if ref:cfg[key]=get_secret(ref['service'],ref['account'])
    return cfg
def store_config(path,config):
    path=Path(path);cfg=dict(config)
    for key in ('app_secret','access_token'):
        value=cfg.pop(key,None)
        if value:
            account=str(cfg.get('app_id') if key=='app_secret' else cfg.get('user_id') or cfg.get('app_id'))
            if not account or account=='None':raise ValueError('자격 증명 식별자 없음')
            ref={'service':'hotdeal-radar.threads.'+key,'account':account}
            put_secret(ref['service'],ref['account'],value);cfg[key+'_keychain']=ref
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.credentials-')
    try:
        with os.fdopen(fd,'w') as f:json.dump(cfg,f,ensure_ascii=False,indent=2)
        os.chmod(tmp,0o600);os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
