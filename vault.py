"""Optional, per-user Windows Credential Manager entries."""
PREFIX="EcodanTracker/"
def save(service,pair):
    import win32cred as w
    w.CredWrite(dict(Type=w.CRED_TYPE_GENERIC,TargetName=PREFIX+service,
        UserName=pair[0],CredentialBlob=pair[1],
        Persist=w.CRED_PERSIST_LOCAL_MACHINE),0)

def load(service):
    import win32cred as w
    import pywintypes
    try:
        item=w.CredRead(PREFIX+service,w.CRED_TYPE_GENERIC)
    except pywintypes.error as e:
        if e.winerror==1168: return None
        raise
    blob=item["CredentialBlob"]
    return item["UserName"],blob.decode("utf-16-le").rstrip("\x00") if isinstance(blob,bytes) else blob
