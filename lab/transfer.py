"""Local OpenSSH subsystem test over stdio without an SSH listener."""
import pwd
import subprocess
import tempfile
import secrets
from pathlib import Path
from verify import require


def transfer(site, sites):
    name = site['linux_user']
    user = pwd.getpwnam(name)
    group = f'hera_{name}.slice' if site['backend']=='systemd' else f'user-{user.pw_uid}.slice'
    with tempfile.TemporaryDirectory(dir='/run') as tmp:
        root = Path(tmp)
        root.chmod(0o755)
        for child in ('etc','data','dev'):
            (root/child).mkdir()
        (root/'etc/passwd').write_text(f'{name}:x:{user.pw_uid}:{user.pw_gid}::/data:/bin/false\n')
        props = ['User='+name,'Group='+name,'Slice='+group,'RootDirectory='+tmp,
                 'ProtectSystem=strict','BindPaths='+site['volume']+':/data','ReadWritePaths=/data',
                 'PrivateNetwork=yes','PrivateDevices=yes','NoNewPrivileges=yes','CapabilityBoundingSet=',
                 'RestrictNamespaces=yes','RestrictAddressFamilies=AF_UNIX','UMask=0077']
        for binary in ['/usr/lib/openssh/sftp-server','/lib/x86_64-linux-gnu/libc.so.6',
                       '/lib64/ld-linux-x86-64.so.2']:
            props.append('BindReadOnlyPaths='+binary)
        server = ['systemd-run','--quiet','--pipe','--wait','--collect']
        server += ['--property='+p for p in props]+['/usr/lib/openssh/sftp-server','-d','/data']
        cmd = ['sftp','-q','-b','-','-D',' '.join(server),'localhost']
        def batch(script):
            return subprocess.run(cmd,input=script,text=True,capture_output=True,timeout=15)
        token = secrets.token_hex(12)
        with tempfile.TemporaryDirectory() as local:
            source = Path(local)/'source'
            target = Path(local)/'target'
            source.write_text(token)
            result = batch(f'put {source} {token}\nget {token} {target}\nrm {token}\n')
            require(result.returncode==0 and target.read_text()==token,result.stderr)
            for other in sites:
                if other!=site:
                    result = batch(f"get {other['volume']}/own {target}\n")
                    require(result.returncode!=0 and ('not found' in result.stderr.lower() or 'no such file' in result.stderr.lower()), result.stderr)
