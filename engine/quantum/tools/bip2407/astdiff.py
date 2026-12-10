import ast,sys
def funcs(path):
    t=ast.parse(open(path).read())
    out={}
    for n in ast.walk(t):
        if isinstance(n,(ast.FunctionDef,ast.ClassDef)):
            b=n.body
            if b and isinstance(b[0],ast.Expr) and isinstance(getattr(b[0],'value',None),ast.Constant) and isinstance(b[0].value.value,str): b=b[1:]
            m=type(n)(**{**n.__dict__,'body':b}) if False else None
            n2=ast.parse(ast.unparse(n)).body[0]
            bb=n2.body
            if bb and isinstance(bb[0],ast.Expr) and isinstance(getattr(bb[0],'value',None),ast.Constant) and isinstance(bb[0].value.value,str): n2.body=bb[1:] or [ast.Pass()]
            # drop annotations for semantic compare
            for x in ast.walk(n2):
                if isinstance(x,ast.arg): x.annotation=None
                if isinstance(x,(ast.FunctionDef,)): x.returns=None
                if isinstance(x,ast.AnnAssign): pass
            out[n.name]=ast.dump(n2)
    consts={}
    for n in t.body:
        if isinstance(n,(ast.Assign,ast.AnnAssign)):
            tg=n.targets[0] if isinstance(n,ast.Assign) else n.target
            if isinstance(tg,ast.Name) and n.value is not None: consts[tg.id]=ast.unparse(n.value)
    return out,consts
a,ac=funcs(sys.argv[1]); b,bc=funcs(sys.argv[2])
print("removed:",sorted(set(a)-set(b))); print("added:",sorted(set(b)-set(a)))
print("changed (semantics, annotations/docstrings ignored):",sorted(k for k in set(a)&set(b) if a[k]!=b[k]))
print("const changes:",{k:(ac.get(k),bc.get(k)) for k in set(ac)|set(bc) if ac.get(k)!=bc.get(k)})
