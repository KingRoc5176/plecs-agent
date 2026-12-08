import xmlrpc.client

proxy = xmlrpc.client.ServerProxy(
    "http://localhost:1080",
    allow_none=True
)

print(proxy.system.methodHelp("plecs.simulate"))
print(proxy.system.methodHelp("plecs.scope"))
print(proxy.system.methodHelp("plecs.analyze"))