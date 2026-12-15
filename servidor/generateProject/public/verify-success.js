(() => {
    const url = new URL(window.location.href)
    const pathname = url.pathname.replace(/\/+$/, '')
    const projectBase = pathname.replace(/\/verify-success\.html$/, '')
    const defaultRedirectTo = `${window.location.origin}${projectBase}/verify-success.html`
    const token = url.searchParams.get('token') || url.searchParams.get('token_hash')
    const pkceCode = url.searchParams.get('code')
    const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ''))
    const errorCode = url.searchParams.get('error_code') || hashParams.get('error_code') || url.searchParams.get('error') || hashParams.get('error')
    const errorDescription = url.searchParams.get('error_description') || hashParams.get('error_description')
    const infoMessage = url.searchParams.get('message') || hashParams.get('message')
    const type = url.searchParams.get('type') || hashParams.get('type') || 'magiclink'
    const hasSession = hashParams.has('access_token')

    const title = document.getElementById('title')
    const description = document.getElementById('description')
    const secondary = document.getElementById('secondary')
    const details = document.getElementById('details')
    const detailsTitle = document.getElementById('details-title')
    const detailsBody = document.getElementById('details-body')
    const muted = document.getElementById('muted')
    const icon = document.getElementById('icon')

    const setIcon = (variant, symbol) => {
        icon.classList.remove('loading-icon', 'info-icon', 'error-icon')
        if (variant) icon.classList.add(variant)
        icon.textContent = symbol
    }

    const UI_MESSAGES = {
        'invite': {
            loadingTitle: 'Confirmando seu convite...',
            loadingDesc: 'Estamos validando o link de acesso.',
            successTitle: 'Convite aceito com sucesso!',
            successDesc: 'Sua conta foi confirmada e o acesso ao projeto foi liberado.',
            successSecondary: 'Você pode fechar esta página e fazer login no sistema.'
        },
        'magiclink': {
            loadingTitle: 'Autenticando seu acesso...',
            loadingDesc: 'Estamos validando seu link de acesso seguro.',
            successTitle: 'Acesso confirmado!',
            successDesc: 'Sua autenticação foi validada com segurança.',
            successSecondary: 'Você já pode retornar ao aplicativo.'
        },
        'signup': {
            loadingTitle: 'Confirmando seu cadastro...',
            loadingDesc: 'Estamos validando seu endereço de e-mail.',
            successTitle: 'Conta ativada com sucesso!',
            successDesc: 'Seu e-mail foi confirmado e sua conta já está pronta.',
            successSecondary: 'Agora você pode fazer login no sistema.'
        },
        'recovery': {
            loadingTitle: 'Confirmando redefinição de senha...',
            loadingDesc: 'Estamos validando seu link de recuperação.',
            successTitle: 'Link de recuperação confirmado!',
            successDesc: 'Sua identidade foi validada para redefinir a senha.',
            successSecondary: 'Retorne ao aplicativo para definir sua nova senha.'
        },
        'email_change': {
            loadingTitle: 'Confirmando alteração de e-mail...',
            loadingDesc: 'Estamos validando a alteração solicitada.',
            successTitle: 'E-mail alterado com sucesso!',
            successDesc: 'Seu novo endereço de e-mail foi confirmado.',
            successSecondary: 'Use suas credenciais atualizadas para acessar.'
        }
    }

    const messages = UI_MESSAGES[type] || UI_MESSAGES['magiclink']

    if (errorCode) {
        setIcon('error-icon', '!')
        title.textContent = errorCode === 'otp_expired'
            ? 'Link expirado ou já utilizado'
            : 'Não foi possível concluir a verificação'
        description.textContent = errorCode === 'otp_expired'
            ? 'Este link de autenticação já expirou ou foi utilizado anteriormente.'
            : (errorDescription || 'O link informado não é válido para concluir esta operação.')
        secondary.textContent = 'Solicite um novo código ou link diretamente no aplicativo.'
        muted.textContent = errorCode === 'otp_expired'
            ? 'Por segurança, cada link expira rapidamente e pode ser usado apenas uma vez.'
            : (errorDescription ? `Detalhe técnico: ${errorDescription}` : 'Por segurança, cada link pode ser usado apenas uma vez.')
        return
    }

    if (infoMessage && !hasSession && !pkceCode) {
        setIcon('info-icon', 'i')
        title.textContent = 'Primeira confirmação concluída'
        description.textContent = 'Confirmação recebida. Para concluir a troca de e-mail, abra também o link enviado ao outro endereço informado.'
        secondary.textContent = 'Até a confirmação dos dois endereços, seu e-mail atual continua ativo.'
        details.classList.remove('hidden')
        if (detailsTitle) detailsTitle.innerHTML = '<strong>Próximo passo:</strong>'
        if (detailsBody) detailsBody.textContent = 'Verifique a outra caixa de entrada para finalizar a alteração.'
        muted.textContent = 'Aguardando a confirmação no segundo endereço de e-mail.'
        return
    }

    if (hasSession || pkceCode) {
        setIcon('', '✓')
        title.textContent = messages.successTitle
        description.textContent = messages.successDesc
        secondary.textContent = messages.successSecondary
        details.classList.remove('hidden')
        muted.textContent = pkceCode
            ? 'Verificação concluída (código PKCE emitido).'
            : 'Sessão validada com sucesso.'
        return
    }

    if (token) {
        setIcon('loading-icon', '…')
        title.textContent = messages.loadingTitle
        description.textContent = messages.loadingDesc

        const verifyUrl = new URL(`${window.location.origin}${projectBase}/auth/v1/verify`)
        verifyUrl.searchParams.set('token', token)
        verifyUrl.searchParams.set('type', type)
        verifyUrl.searchParams.set('redirect_to', defaultRedirectTo)
        window.location.replace(verifyUrl.toString())
        return
    }

    setIcon('error-icon', '!')
    title.textContent = 'Link inválido ou incompleto'
    description.textContent = 'Não foi possível localizar os dados necessários para confirmar o acesso.'
    secondary.textContent = 'Abra novamente o link a partir do e-mail ou utilize o código de 6 dígitos no aplicativo.'
    muted.textContent = 'Se o problema continuar, solicite um novo e-mail.'
})()
